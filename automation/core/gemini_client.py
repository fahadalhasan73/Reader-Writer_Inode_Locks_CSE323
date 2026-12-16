import json,time
from google import genai
from google.genai import types,errors
from httpx import TransportError
KEYS=('name','rationale','rwlock_c','rwlock_h','algorithm_family','functional_changes','optimization_targets','expected_improvements','correctness_argument','potential_tradeoffs')
class GeminiRequestError(RuntimeError): pass
class InvalidResponseError(ValueError): pass
def get_models(cfg): return list(dict.fromkeys([cfg['primary_model'],*cfg.get('fallback_models',[])]))
def validate_policy(text):
    try: obj=json.loads(text)
    except (ValueError,TypeError) as e: raise InvalidResponseError('Invalid JSON') from e
    if not isinstance(obj,dict) or any(not isinstance(obj.get(k),str) or not obj[k].strip() for k in KEYS): raise InvalidResponseError('Missing or invalid policy fields')
    return obj
def request(key,cfg,prompt,generation_config,validator,directory=None,timeout=None):
    retry=cfg['retry']; failures=[]; counter=0
    client=genai.Client(api_key=key,http_options=types.HttpOptions(timeout=int(1000*(timeout or cfg['connection']['timeout_seconds']))))
    try:
        for model in get_models(cfg):
            for i in range(retry['max_attempts']):
                counter+=1; print(f'[INFO] Using model: {model}; attempt {i+1}',flush=True)
                try:
                    start=time.monotonic(); response=client.models.generate_content(model=model,contents=prompt,config=generation_config)
                    text=response.text or ''
                    if directory: (directory/f'response-{counter}.txt').write_text(text)
                    result=validator(text); print(f'[PASS] Response received in {time.monotonic()-start:.2f} seconds',flush=True); return result,model
                except (errors.APIError,TransportError,TimeoutError,InvalidResponseError) as e:
                    code=getattr(e,'code',None); failures.append({'model':model,'attempt':i+1,'code':code,'message':str(e).replace(key,'[REDACTED]')})
                    if directory: (directory/'api_errors.json').write_text(json.dumps(failures,indent=2))
                    if isinstance(e,errors.APIError) and code not in cfg['fallback_on']: raise GeminiRequestError(f'API error {code}') from None
                    if code==404: break
                    if i+1<retry['max_attempts']: time.sleep(min(retry['max_delay_seconds'],retry['initial_delay_seconds']*retry['backoff_multiplier']**i))
        raise GeminiRequestError('All configured models exhausted')
    finally: client.close()
def generate(key,cfg,prompt,d):
    generation=dict(cfg['generation']); generation.update(response_mime_type='application/json',response_schema={'type':'object','properties':{k:{'type':'string'} for k in KEYS},'required':list(KEYS)})
    return request(key,cfg,prompt,types.GenerateContentConfig(**generation),validate_policy,d)
def health_check(key, cfg):

    def validate(text):
        try:
            obj = json.loads(text)

        except ValueError as e:
            raise InvalidResponseError(
                "Invalid health JSON"
            ) from e

        if not isinstance(obj, dict):
            raise InvalidResponseError(
                "Health response must be a JSON object"
            )

        answer = obj.get("answer")

        if not isinstance(answer, str) or not answer.strip():
            raise InvalidResponseError(
                "Missing or invalid health-check answer"
            )

        # Preserve compatibility with check_api.py.
        # The health checker expects a string, not a dictionary.
        return answer

    config = types.GenerateContentConfig(
        max_output_tokens=cfg["health_check"]["max_output_tokens"],
        response_mime_type="application/json",
        response_schema={
            "type": "object",
            "properties": {
                "answer": {
                    "type": "string"
                }
            },
            "required": ["answer"]
        }
    )

    return request(
        key,
        cfg,
        "Explain writer starvation in two concise sentences.",
        config,
        validate,
        timeout=cfg["health_check"]["timeout_seconds"]
    )

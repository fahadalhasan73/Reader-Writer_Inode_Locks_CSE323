"""Conservative C lexical fingerprint, not a semantic equivalence proof."""
import re, hashlib, json
TOKEN = re.compile(r'''(?P<comment>/\*.*?\*/|//[^\n]*)|(?P<literal>(?:u8|[LuU])?"(?:\\.|[^"\\])*"|(?:[LuU])?'(?:\\.|[^'\\])*')|(?P<nl>\n)|(?P<space>[^\S\n]+)|(?P<word>[A-Za-z_][A-Za-z_0-9]*)|(?P<number>(?:\d|\.\d)(?:[eEpP][+-]|[A-Za-z_0-9.])*)|(?P<op>##|%:%:|>>=|<<=|\.\.\.|->|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||[+*/%&|^\-]=|<:|:>|<%|%>|%:|.)''', re.S)
def tokens(source):
    source=source.replace('\r\n','\n').replace('\r','\n')
    source=re.sub(r'\\\n','',source)
    out=[]; start=True; directive=False; spaced=False
    for m in TOKEN.finditer(source):
        k=m.lastgroup; v=m.group()
        if k in ('comment','space'):
            spaced=True
            # Block comments are replaced by a space in C translation.
            continue
        if k=='nl':
            if directive: out.append(('end-directive',''))
            start=True; directive=False; spaced=True; continue
        if start and v in ('#','%:'):
            directive=True; out.append(('directive',''))
        # Preserve directive spacing conservatively (macro definition semantics).
        if directive and spaced and not start: out.append(('space',' '))
        out.append((k,v)); start=False; spaced=False
    if directive: out.append(('end-directive',''))
    return out

def normalized_digest(candidate):
    data=[tokens(candidate[k]) for k in ('rwlock_c','rwlock_h')]
    return hashlib.sha256(json.dumps(data,separators=(',',':')).encode()).hexdigest()

def source_from_archive(root, record):
    d=root/record['archive_path']
    return {k:(d/f).read_text() for k,f in [('rwlock_c','rwlock.c'),('rwlock_h','rwlock.h')]}

def index_sources(root, manual, history):
    index={}
    for name, candidate in manual.items():
        index.setdefault(normalized_digest(candidate),name)
    for r in history:
        try: candidate=source_from_archive(root,r)
        except FileNotFoundError: continue
        index.setdefault(normalized_digest(candidate),r['archive_path'])
    return index

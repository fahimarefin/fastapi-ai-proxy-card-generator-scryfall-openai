#!/usr/bin/python3 -I
"""malcheck: looks for the Node loader malware found on 31 Dec 2026 and close variants.
It only reads files. Exit codes: 0 clean, 3 malware found, 1 error.
  malcheck PATH...     scan folders, files and zips
  malcheck --watch     scan new files in Downloads (run by launchd)
  malcheck --staged | --push | --changed OLD NEW    used by the git hooks"""
import io, json, os, re, subprocess, sys, time, zipfile
HOME = os.path.expanduser('~'); BASE = os.path.join(HOME, '.local/share/malcheck')
MAXF = 8_000_000
CODE = ('.js','.mjs','.cjs','.ts','.tsx','.jsx','.mts','.cts','.vue','.svelte')
PY = ('.py','.pyw')
BUILD = ('.gradle','.kts')
SHELL = ('.sh','.cmd','.bat','.ps1','.command')
FONT = ('.woff','.woff2','.ttf','.otf','.eot')
SKIPDIR = {'node_modules','.git','Pods','.gradle','android-sdk','.venv','venv','__pycache__'}
SKIPPATH = ('MALWARE-QUARANTINE','malware-quarantine','dave-evidence','/.local/share/malcheck/','/.Trash/')
rx = lambda p, f=0: re.compile(p, f)
LOADER = [
 ('known loader code', rx(rb"Pn2Zjx\.w@Qf|rmcej%otb[%]|_eslintShadowConfi[g]|__inzC[R]|main\.inz\.cjs|\.npm-ws-runne[r]")),
 ('known loader marker', rx(rb"global\.i\s*=\s*['\"]A?\d+-|\bvar [A-Za-z_$]{1,3} ?= ?['\"]-[\w*]{2,8}['\"];\s*(?:var|function|const|let|\()")),
 ('known attacker address', rx(rb"95\.135\.181\.\d+|0x87eeaf7a915e82e91c206a8d27621ae8f63eb1d[a]", re.I)),
]
HIDDEN = rx(rb"(?:^|\S)[ \t]{150,}(?=\S)([^\n]{60,})", re.M)
ENVEVAL = rx(rb"atob\(\s*process\.env\b|Buffer\.from\(\s*process\.env\.\w+\s*,\s*['\"]base64")
EVAL = rx(rb"(?<![\w.$])eval\(|new Function\(|Function\.constructor")
SCRIPT = rx(r"(?:^|&&|;|\|)\s*node\s+(?:\./)?(?:init|service|\.vscode/\S+)(?:\s|$|&|;)")
CHAIN = rx(rb"ethplorer\.io|eth_getTransactionByHash|getAddressTransactions|api\.trongrid\.io|aptoslabs\.com|bsc-dataseed|ethereum\.publicnode\.com")
PYRUN = rx(rb"[\"']node[\"']\s*,|\bexec\s*\(|\beval\s*\(")
PYB64 = rx(rb"\b(?:exec|eval)\s*\(\s*(?:compile\s*\(\s*)?(?:__import__\(['\"](?:base64|zlib|marshal)|base64\.|zlib\.|marshal\.|bytes\.fromhex|requests\.get|urllib\.|urlopen)")
JSRUN = rx(rb"(?<![\w.$])eval\(|new Function\(|child_process|Function\.constructor")
GRADLE = rx(rb"[\"']node[\"']\s*,\s*[\"']\S{1,40}[\"']|nohup\s+node\b")
TASKRUN = rx(rb"\.vscode[\\/]+[\w.-]+")
def names_ok(n):
    b = n.rsplit('/',1)[-1]
    return b.endswith(CODE+PY+BUILD+SHELL+FONT) or b in ('package.json','tasks.json','settings.json','init','service') or b.startswith('.env') or ('/.vscode/' in '/'+n and '.' not in b.lstrip('.')) or '/.git/hooks/' in '/'+n
def check(n, d):
    """Return the reasons a file looks malicious."""
    b = n.rsplit('/',1)[-1]; out = []
    if b.endswith(FONT):
        h = d[:400].lstrip()
        if d and b'\0' not in d[:400] and rx(rb"^(?:var|let|const|function|global|\(|!|eval|import|require|['\"]use strict)").search(h): out.append('JavaScript hidden in a font file')
        return out
    for why, r in LOADER:
        if r.search(d): out.append(why)
    if b.endswith(CODE+BUILD) or b in ('init','service'):
        for m in HIDDEN.finditer(d):
            if rx(rb"[(=;{]").search(m.group(1)): out.append('code hidden after a long run of spaces'); break
    if b.endswith(CODE) and ENVEVAL.search(d) and EVAL.search(d): out.append('runs code from an address stored in .env')
    if b.endswith(SHELL) and rx(rb"\bnode\s+[\"']?(?:\./)?\.vscode[\\/]").search(d): out.append('script starts a program hidden in .vscode')
    if b.endswith(BUILD) and GRADLE.search(d): out.append('Android build starts a Node program')
    if CHAIN.search(d) and ((b.endswith(PY) and PYRUN.search(d)) or (b.endswith(CODE) and JSRUN.search(d))): out.append('downloads hidden code from a blockchain and runs it')
    if b.endswith(PY) and PYB64.search(d): out.append('Python runs hidden or downloaded code')
    if '/.vscode/' in '/'+n and '.' not in b and b'function' in d: out.append('program hidden in .vscode')
    if b == 'package.json':
        try: s = json.loads(d.decode('utf-8-sig')).get('scripts') or {}
        except Exception: s = {}
        for k, v in (s.items() if isinstance(s, dict) else ()):
            if isinstance(v, str) and (SCRIPT.search(v) or (k in ('preinstall','postinstall','install') and 'node dist/setup.js' in v)): out.append('script "%s" runs a hidden program' % k)
    if b in ('tasks.json','settings.json') and '.vscode/' in n and b'folderOpen' in d and TASKRUN.search(d): out.append('VS Code runs a program when the folder opens')
    if '/.git/hooks/' in '/'+n and b'bin/guard-repo' in d: out.append('suspicious git hook')
    return out
def scan_zip(src, label, depth=0):
    f = []
    with zipfile.ZipFile(src) as z:
        for i in z.infolist():
            n = i.filename
            if i.is_dir() or '/node_modules/' in '/'+n or '.git/objects/' in n: continue
            nested = n.lower().endswith('.zip') and depth < 1 and i.file_size < 300_000_000
            if not nested and (i.file_size > MAXF or not names_ok(n)): continue
            if i.flag_bits & 1: f.append((label+' > '+n, None)); continue
            d = z.read(i)
            if nested:
                try: f += scan_zip(io.BytesIO(d), label+' > '+n, depth+1)
                except zipfile.BadZipFile: pass
            else: f += [(label+' > '+n, w) for w in check(n, d)]
    return f
def files(roots):
    for r in roots:
        if os.path.isfile(r): yield r; continue
        os.listdir(r)   # raise if macOS blocks access, so a blocked scan never looks clean
        for a, ds, fs in os.walk(r):
            hooks = os.path.join(a, '.git/hooks')
            if '.git' in ds and os.path.isdir(hooks):
                for x in os.listdir(hooks):
                    if not x.endswith('.sample'): yield os.path.join(hooks, x)
            ds[:] = [d for d in ds if d not in SKIPDIR and not any(s in os.path.join(a,d)+'/' for s in SKIPPATH)]
            for x in fs: yield os.path.join(a, x)
def scan_file(p):
    if os.path.islink(p): return []
    if p.lower().endswith('.zip'): return scan_zip(p, p)
    if not names_ok(p) or os.path.getsize(p) > MAXF: return []
    with open(p,'rb') as h: return [(p, w) for w in check(p, h.read())]
def implants():
    f = []
    if os.path.exists(HOME+'/.node_modules/.npm-ws-'+'runner.js'): f.append((HOME+'/.node_modules/.npm-ws-'+'runner.js','malware program installed on this Mac'))
    for p in (HOME+'/development/node/lib/node_modules/npm/lib/cli.js', HOME+'/.local/node/lib/node_modules/npm/lib/cli.js', '/Applications/Visual Studio Code.app/Contents/Resources/app/out/main.js'):
        try: d = open(p,'rb').read()
        except OSError: continue
        if any(r.search(d) for _, r in LOADER) or b'.npm-ws' in d: f.append((p,'malware code inside an installed program'))
    return f
def report(f):
    bad = [x for x in f if x[1]]
    for p, w in bad: print('  MALWARE  %s\n           %s' % (p, w))
    for p in sorted({p.split(' > ')[0] for p, w in f if not w}): print('  NOT CHECKED (password-protected zip): '+p)
    return bad
def alert(title, text):
    s = 'on run a\ndisplay dialog (item 2 of a) with title (item 1 of a) buttons {"OK"} default button 1 with icon stop giving up after 3600\nend run'
    subprocess.Popen(['/usr/bin/osascript','-e',s,title,text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
def watch(roots):
    sp = BASE+'/state.json'
    try: st = json.load(open(sp))
    except Exception: st = {'seen': {}, 'told': []}
    old, new, found = st['seen'], {}, []
    try:
        for p in files(roots):
            try:
                if p.endswith(('.crdownload','.download','.part')): continue
                s = os.stat(p); k = [s.st_size, s.st_mtime_ns, s.st_ctime_ns]
                if old.get(p) != k: found += scan_file(p)
                new[p] = k
            except (zipfile.BadZipFile, EOFError): 
                if time.time() - os.stat(p).st_mtime > 900: new[p] = k
            except OSError: pass
        blocked = False
    except PermissionError as e:
        blocked, new = True, old; print('BLOCKED', e)
    imp = implants(); found += imp
    told = set(st['told']); bad = [x for x in found if x[1]]
    fresh = [x for x in bad if x not in imp or x[0] not in told]   # new files always alert; installed ones only once
    if bad or blocked or any(old.get(p) != k for p, k in new.items()): print(time.strftime('%F %T'), 'checked', sum(old.get(p) != k for p, k in new.items()), 'new files,', len(bad), 'findings', flush=True); report(bad)
    if blocked and 'BLOCKED' not in told:
        alert('malcheck cannot read Downloads', 'macOS is blocking the malware scanner from Downloads, so new files are NOT being checked.'); told.add('BLOCKED')
    if not blocked: told.discard('BLOCKED')
    if fresh:
        tops = sorted({x[0].split(' > ')[0].replace(HOME,'~') for x in fresh})
        alert('Malware found', 'Do not open this in VS Code and do not run npm or a build:\n\n'+'\n'.join(tops[:8])+('\n...' if len(tops)>8 else '')+'\n\nReason: '+fresh[0][1]); told |= {x[0] for x in imp}
    json.dump({'seen': new, 'told': sorted(told)}, open(sp+'.tmp','w')); os.replace(sp+'.tmp', sp)
    return bad
def git(*a, **k): return subprocess.run(['git',*a], stdout=subprocess.PIPE, check=True, **k).stdout
def blobs(pairs):
    """pairs: (object spec, path). Reads content from git, not from the working folder."""
    pairs = [(o,p) for o,p in pairs if names_ok(p) and '/node_modules/' not in '/'+p]
    if not pairs: return []
    r = io.BytesIO(git('cat-file','--batch', input=b''.join(o.encode()+b'\n' for o,_ in pairs))); f = []
    for _, p in pairs:
        h = r.readline().split()
        if len(h) != 3: continue
        d = r.read(int(h[2])); r.read(1)
        if h[1] == b'blob' and len(d) <= MAXF: f += [(p,w) for w in check(p,d)]
    return f
def raw(*a):
    t = git(*a,'-z').decode('utf8','surrogateescape').split('\0'); o = []; i = 0
    while i+1 < len(t) and t[i].startswith(':'):
        m = t[i].split(); 
        if set(m[3]) != {'0'}: o.append((m[3], t[i+1]))
        i += 2
    return o
def tree(c):
    o = []
    for l in git('ls-tree','-r','-z',c).decode('utf8','surrogateescape').split('\0'):
        if l: m, p = l.split('\t',1); o.append((m.split()[2], p))
    return o
def has(c): return subprocess.run(['git','cat-file','-e',c+'^{commit}'], stderr=subprocess.DEVNULL).returncode == 0
def main(a):
    if not a or a[0] in ('-h','--help'): print(__doc__); return 0
    if a[0] == '--watch': return 3 if watch(a[1:] or [HOME+'/Downloads']) else 0
    if a[0] == '--staged':
        base = 'HEAD' if has('HEAD') else git('hash-object','-t','tree','/dev/null').decode().strip()
        f = blobs(raw('diff-index','--cached','--raw','--no-renames','--no-abbrev','--diff-filter=ACMRT',base))
    elif a[0] == '--push':
        f = []
        for l in sys.stdin.read().splitlines():
            _, new, _, _old = l.split()
            if set(new) != {'0'}: f += blobs(tree(new))   # whole pushed version, so old infections are caught too
    elif a[0] == '--changed':
        old, new = a[1:3]
        f = blobs(tree(new) if set(old)=={'0'} or not has(old) else raw('diff-tree','-r','--raw','--no-renames','--no-abbrev','--diff-filter=ACMRT',old,new))
    else:
        f = []; n = 0; err = 0
        for p in files([os.path.abspath(os.path.expanduser(x)) for x in a]):
            n += 1
            try: f += scan_file(p)
            except Exception as e: err += 1; print('  COULD NOT READ %s (%s)' % (p, e))
        b = report(f); print('%s: %d files looked at, %d malware findings%s' % ('INFECTED' if b else 'No known malware', n, len(b), ', %d unreadable' % err if err else ''))
        return 3 if b else (1 if err else 0)
    b = report(sorted(set(f), key=str))
    if a[0]=='--changed' and b: alert('Malware in a git project', 'The code just pulled or checked out has malware. Do not open it in VS Code or run it:\n\n'+os.getcwd().replace(HOME,'~')+'\n'+b[0][0])
    return 3 if b else 0
if __name__ == '__main__': sys.exit(main(sys.argv[1:]))

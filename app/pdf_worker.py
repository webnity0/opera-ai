"""Bound PDF parsing resources in a child process; not a full sandbox."""
import json, sys

def main():
    if sys.platform != 'win32':
        import resource

        limits = [(resource.RLIMIT_CPU, 20, 22), (resource.RLIMIT_CORE, 0, 0)]
        if sys.platform.startswith('linux'):
            limits.append((resource.RLIMIT_AS, 768 * 1024**2, 768 * 1024**2))
        for kind, soft, hard in limits:
            current_soft, current_hard = resource.getrlimit(kind)
            if current_hard != resource.RLIM_INFINITY:
                hard = min(hard, current_hard)
            if current_soft != resource.RLIM_INFINITY:
                soft = min(soft, current_soft)
            resource.setrlimit(kind, (min(soft, hard), hard))
    from .pdf_tools import analyze_pdf, validate_pdf, MAX_BYTES
    try:
        data=sys.stdin.buffer.read(MAX_BYTES+1)
        result=analyze_pdf(data) if sys.argv[1]=='analyze' else bool(validate_pdf(data))
        print(json.dumps({'result':result}))
    except ValueError as e:
        print(json.dumps({'error':str(e)}))

if __name__=='__main__': main()

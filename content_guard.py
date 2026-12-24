"""Conservative local redaction. Heuristics, not a complete DLP boundary."""
import re

PEM=re.compile(r"-----BEGIN [^\r\n-]*PRIVATE KEY-----.*?(?:-----END [^\r\n-]*PRIVATE KEY-----|\Z)",re.S)
ASSIGN=re.compile(r"""(?im)(\b(?:[\w-]*(?:password|passwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|connection[_-]?string)[\w-]*)["']?\s*[:=]\s*)([^\r\n]+)""")
TOKEN=re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,})\b")
URI=re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@")
BEARER=re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/-]{12,}={0,2}")

def redact(text):
    text=PEM.sub(lambda m:"[REDACTED PRIVATE KEY]"+"\n"*m.group().count("\n"),text)
    text=ASSIGN.sub(lambda m:m.group(1)+"[REDACTED]",text)
    text=TOKEN.sub("[REDACTED]",text)
    text=URI.sub(r"\1[REDACTED]@",text)
    return BEARER.sub(r"\1[REDACTED]",text)

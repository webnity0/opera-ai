"""Conservative text extraction; suggestions are never treated as verified dates."""
import io
import re
import unicodedata
from datetime import date
from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject
from .ocr_tools import extract_scan

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30

PASSIVE_ANNOTATIONS = {
    '/Text', '/FreeText', '/Line', '/Square', '/Circle', '/Polygon', '/PolyLine',
    '/Highlight', '/Underline', '/Squiggly', '/StrikeOut', '/Stamp', '/Caret',
    '/Ink', '/Popup', '/Widget',
}
ACTION_TYPES = {
    '/JavaScript', '/Launch', '/URI', '/GoTo', '/GoToR', '/GoToE', '/SubmitForm',
    '/ResetForm', '/ImportData', '/Rendition', '/Movie', '/Sound', '/Named',
    '/Hide', '/SetOCGState', '/Thread', '/Trans', '/GoTo3DView', '/RichMediaExecute',
}


def check_pdf_objects(root):
    pending = [root]
    seen_refs = set()
    seen_objects = set()
    inspected = 0
    while pending:
        obj = pending.pop()
        inspected += 1
        if inspected > 100_000:
            raise ValueError('Structure PDF trop complexe.')
        if isinstance(obj, IndirectObject):
            key = (obj.idnum, obj.generation)
            if key in seen_refs:
                continue
            seen_refs.add(key)
            pending.append(obj.get_object())
            continue
        if not isinstance(obj, (ArrayObject, DictionaryObject)) or id(obj) in seen_objects:
            continue
        seen_objects.add(id(obj))
        if isinstance(obj, ArrayObject):
            pending.extend(obj)
            continue

        if any(key in obj for key in ('/AF', '/EmbeddedFiles', '/EF')) or obj.get('/Type') == '/EmbeddedFile':
            raise ValueError('PDF avec pièce jointe intégrée non accepté. Conservez l’original et créez une copie PDF via la fonction Imprimer de votre lecteur.')
        if (any(key in obj for key in ('/AA', '/OpenAction', '/JavaScript', '/JS', '/XFA', '/RichMediaContent'))
                or obj.get('/Type') == '/Action' or str(obj.get('/S')) in ACTION_TYPES):
            raise ValueError('PDF avec action active non accepté. Conservez l’original et créez une copie PDF aplatie dans votre lecteur.')
        if '/AcroForm' in obj:
            form = obj['/AcroForm']
            if not isinstance(form, DictionaryObject) or not isinstance(form.get('/Fields'), ArrayObject):
                raise ValueError('Formulaire PDF invalide. Conservez l’original et créez une copie PDF aplatie.')
        pending.extend(obj.values())


def validate_pdf(data):
    if not data or len(data) > MAX_BYTES:
        raise ValueError('PDF limité à 10 Mo.')
    if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-4096:]:
        raise ValueError('Fichier PDF invalide.')
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ValueError('PDF protégé par mot de passe non accepté.')
        if not 1 <= len(reader.pages) <= MAX_PAGES:
            raise ValueError('PDF limité à 30 pages.')
        check_pdf_objects(reader.root_object)
        for page in reader.pages:
            annotations = page.get('/Annots', [])
            if hasattr(annotations, 'get_object'):
                annotations = annotations.get_object()
            for reference in annotations:
                annotation = reference.get_object()
                if '/A' in annotation or annotation.get('/Subtype') not in PASSIVE_ANNOTATIONS:
                    raise ValueError('Annotation PDF non prise en charge. Conservez l’original et créez une copie PDF aplatie.')
        return reader
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('PDF illisible.') from exc

def analyze_pdf(data):
    reader = validate_pdf(data)
    parts = []
    for page in reader.pages[:10]:
        try:
            contents = page.get_contents()
            if contents and len(contents.get_data()) > 2_000_000:
                continue
            parts.append((page.extract_text() or '')[:12000])
        except Exception:
            continue
    text = '\n'.join(parts)[:60000]
    method = 'text_rules'
    if not text.strip():
        text = extract_scan(data, len(reader.pages))
        if text.strip(): method = 'ocr_rules'
    return analyze_text(text, len(reader.pages), method)

def analyze_text(text, pages=1, method='text_rules'):
    plain = ''.join(c for c in unicodedata.normalize('NFKD', text.lower()) if not unicodedata.combining(c))
    kinds = [('decennale','Assurance décennale'),('vigilance','Attestation de vigilance URSSAF'),('urssaf','Attestation URSSAF'),('kbis','Extrait Kbis'),('responsabilite civile','Responsabilité civile'),('assurance','Attestation d’assurance')]
    kind = next((label for key,label in kinds if key in plain), '')
    candidates = []
    for m in re.finditer(r'(?:date\s+d[’\']?\s*expiration|expiration|echeance|valable\s+jusqu[’\']?\s*au|validite\s+jusqu[’\']?\s*au|fin\s+de\s+validite)\s*[:\-]?\s*(\d{1,2})[./-](\d{1,2})[./-](\d{4})', plain):
        try:
            value = date(int(m[3]),int(m[2]),int(m[1])).isoformat()
            if value not in candidates: candidates.append(value)
        except ValueError: pass
    # Accept only explicit end-of-validity dates, never infer legal deadlines.
    for m in re.finditer(r'(?:expiration|echeance|valable jusqu[’\']?\s*au|fin de validite)\s*[:\-]?\s*(\d{4})-(\d{2})-(\d{2})', plain):
        try:
            value=date(int(m[1]),int(m[2]),int(m[3])).isoformat()
            if value not in candidates: candidates.append(value)
        except ValueError: pass
    reference_matches = re.findall(r'(?:num[eé]ro|n[°º]|r[eé]f[eé]rence)\s*(?:de\s+)?(?:contrat|police|attestation)\s*[:#]?[ \t]*([A-Z0-9][A-Z0-9./-]{3,49})', text, re.I)
    reference_matches += re.findall(r'(?im)^[ \t]*r[eé]f[eé]rence[ \t]*[:#][ \t]*([A-Z0-9][A-Z0-9./-]{3,49})(?=[ \t]*$)', text)
    references=list(dict.fromkeys(reference_matches))
    sirets=list(dict.fromkeys(re.sub(r'\s','',m) for m in re.findall(r'(?<!\d)\d{3}\s?\d{3}\s?\d{3}\s?\d{5}(?!\d)',text)))
    return {'siret_candidates':sirets[:10], 'reference':references[0] if len(references)==1 else '', 'kind':kind,'expiry':candidates[0] if len(candidates)==1 else '', 'candidate_dates':candidates,'text_found':bool(text.strip()),'pages':pages,'method':method,'warning':'Suggestions à vérifier sur le document original. Si aucune date fiable ne ressort, renseignez-la manuellement.'}

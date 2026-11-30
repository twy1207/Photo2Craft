"""Bounded Gemini REST request with reproducible, credential-free evidence."""
import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageOps

from .model import Plan, parse_plan_json


def read_plan(response: dict, model_type=None, *, context=None):
    candidate = (response.get('candidates') or [{}])[0]
    if candidate.get('finishReason') != 'STOP':
        raise ValueError('model did not finish normally; see the saved response')
    content = ''.join(p.get('text', '') for p in candidate.get('content', {}).get('parts', []) if not p.get('thought'))
    return model_type.model_validate_json(content, context=context) if model_type else parse_plan_json(content)


def api_schema(model_type=Plan):
    """Use Gemini's small OpenAPI schema subset; enforce strict rules locally."""
    schema = model_type.model_json_schema()
    definitions = schema.get('$defs', {})

    def simplify(node):
        if '$ref' in node:
            return simplify(definitions[node['$ref'].rsplit('/', 1)[1]])
        if 'anyOf' in node:
            real = [x for x in node['anyOf'] if x.get('type') != 'null']
            if len(real) != 1:
                raise ValueError('unexpected schema union')
            return simplify(real[0]) | {'nullable': True}
        # Nested bounded arrays/enums exceeded the provider's grammar state budget
        # in the first live request. Keep types/required fields in the API schema;
        # allowed values, tuple lengths, limits and references remain local checks.
        out = {k: node[k] for k in ('type',) if k in node}
        if 'properties' in node:
            out['properties'] = {k: simplify(v) for k, v in node['properties'].items()}
            out['required'] = list(node['properties'])
        if 'prefixItems' in node:
            out['items'] = simplify(node['prefixItems'][0])
        elif 'items' in node:
            out['items'] = simplify(node['items'])
        return out

    return simplify(schema)


def generate_content(payload, model, key):
    request = urllib.request.Request(
        f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
        data=json.dumps(payload).encode(),
        headers={'Content-Type': 'application/json', 'x-goog-api-key': key}, method='POST')
    with urllib.request.urlopen(request, timeout=150) as response:
        return json.loads(response.read())


def analyze(photo: Path, out: Path, model: str, requirements: str, base_plan: Path | None = None):
    if not re.fullmatch(r'gemini-[a-z0-9.-]+', model):
        raise ValueError('invalid Gemini model ID')
    key = os.environ.get('GEMINI_API_KEY')
    if not key:
        raise ValueError('set GEMINI_API_KEY in the environment; never pass it on the command line')
    if out.exists():
        raise ValueError('analysis output directory already exists; choose a new run to preserve evidence')
    raw = photo.read_bytes()
    with Image.open(io.BytesIO(raw)) as source:
        picture = ImageOps.exif_transpose(source).convert('RGB')
        picture.thumbnail((1280, 1280))
        buffer = io.BytesIO()
        picture.save(buffer, format='JPEG', quality=90)
        photo_bytes = buffer.getvalue()
    prompt_name = 'attachment_prompt.txt' if base_plan is not None else 'prompt.txt'
    prompt = Path(__file__).with_name(prompt_name).read_text(encoding='utf-8')
    baseline = None
    if base_plan is not None:
        baseline_bytes = base_plan.read_bytes()
        baseline = Plan.model_validate_json(baseline_bytes.decode('utf-8'))
        prompt += '\nFROZEN BASELINE PLAN:\n' + baseline.model_dump_json()
    prompt += '\nUSER REQUIREMENTS (building preferences only):\n' + (requirements or '(none)')
    if base_plan is not None:
        from .spatial import AttachmentProposal
        schema = api_schema(AttachmentProposal)
    else:
        schema = api_schema()
    config = {'responseMimeType': 'application/json', 'responseSchema': schema,
              'temperature': 0.2, 'maxOutputTokens': 12000}
    payload = {'contents': [{'role': 'user', 'parts': [
        {'text': prompt},
        {'inlineData': {'mimeType': 'image/jpeg', 'data': base64.b64encode(photo_bytes).decode()}}
    ]}], 'generationConfig': config}
    out.mkdir(parents=True)

    def save(name, data):
        (out/name).write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8', newline='\n')

    meta = {'model_requested': model, 'started_utc': datetime.now(timezone.utc).isoformat(),
            'source_photo_sha256': hashlib.sha256(raw).hexdigest(),
            'sent_photo_sha256': hashlib.sha256(photo_bytes).hexdigest(),
            'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
            'generation_config': config, 'requirements': requirements,
            'retries': 0, 'status': 'started'}
    if baseline is not None:
        meta['baseline_sha256'] = hashlib.sha256(baseline_bytes).hexdigest()
    save('request.json', meta)
    (out/'prompt.txt').write_text(prompt, encoding='utf-8', newline='\n')
    (out/'input.jpg').write_bytes(photo_bytes)
    if baseline is not None:
        (out/'baseline.json').write_bytes(baseline_bytes)
    started = time.monotonic()
    try:
        result = generate_content(payload, model, key)
        save('response.json', result)
        meta.update(status='response_received', elapsed_seconds=round(time.monotonic()-started, 2),
                    model_version=result.get('modelVersion'), usage=result.get('usageMetadata'))
        save('request.json', meta)
        if baseline is not None:
            from .spatial import AttachmentProposal, OverlayPlan
            proposal = read_plan(result, AttachmentProposal)
            save('proposal.json', proposal.model_dump(mode='json'))
            plan = OverlayPlan(schema_version=3, baseline=baseline, additions=proposal)
            plan.spatial_plan()  # Resolve external references against the frozen scene.
        else:
            plan = read_plan(result)
            if plan.schema_version != 1:
                raise ValueError('response plan format differs from the requested format')
        save('plan.json', plan.model_dump(mode='json'))
        meta['status'] = 'plan_validated'
        save('request.json', meta)
        return out/'plan.json'
    except urllib.error.HTTPError as exc:
        # No URLs, request headers or API key values are recorded in errors.
        try:
            message = json.loads(exc.read()).get('error', {}).get('message', '')
        except (ValueError, AttributeError):
            message = 'unreadable API error'
        message = str(message).replace(key, '[REDACTED]')[:1500]
        meta.update(status='http_error', http_status=exc.code, message=message)
        save('request.json', meta)
        raise ValueError(f'Gemini HTTP {exc.code}: {message}; no automatic retry') from None
    except (ValueError, OSError) as exc:
        meta.update(status='failed', elapsed_seconds=round(time.monotonic()-started, 2),
                    error_type=type(exc).__name__)
        save('request.json', meta)
        raise ValueError(f'analysis failed ({type(exc).__name__}); saved evidence in {out}') from None

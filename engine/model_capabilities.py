"""Reviewed, exact model identities; unrecognized models use the basic protocol.

Sources and verification boundaries: docs/98-model-capabilities-and-validation.md.
This is protocol metadata, not a claim about writing quality or account access.
"""
import json
from engine.provider_catalog import provider_spec
from engine.subscription import AuthFailure

VERSION = '2026-11-02.1'
REVIEWED = {
    ('openai', 'gpt-4.1'): (1047576, 32768, 'chat_schema', ()),
    ('openai', 'gpt-4.1-2025-04-14'): (1047576, 32768, 'chat_schema', ()),
    ('openai', 'gpt-5.1'): (400000, 128000, 'chat_schema', ('none', 'low', 'medium', 'high')),
    ('openai', 'gpt-5.1-2025-11-13'): (400000, 128000, 'chat_schema', ('none', 'low', 'medium', 'high')),
    ('gemini', 'gemini-2.5-flash'): (1048576, 65536, 'chat_schema', ('none', 'low', 'medium', 'high')),
    ('gemini', 'gemini-3.8-flash'): (1048576, 65536, 'chat_schema', ('low', 'medium', 'high')),
    **{('anthropic', name): (1000000, 128000, 'messages_schema', ()) for name in
       ('claude-fable-5-1', 'claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5')},
}


def capabilities(provider, model):
    spec = provider_spec(provider)
    entry = REVIEWED.get((provider, model))
    return {'version': VERSION, 'model': model, 'provider': provider,
            'endpoint': spec['base'] + ('/messages' if spec['protocol'] == 'anthropic' else
                                       '/responses' if spec['protocol'] == 'deepseek' else '/chat/completions'),
            'reviewed_on': '2026-11-02' if entry else None,
            'context_tokens': entry[0] if entry else None,
            'max_output_tokens': entry[1] if entry else None,
            'structured_output': entry[2] if entry else 'prompt',
            'reasoning_values': list(entry[3]) if entry else [],
            'reasoning_policy': 'provider_default', 'local_output_limit': 8192,
            'estimator': 'utf8_upper_bound', 'live_verified': False}


def schema_subset(schema):
    """Closed, finite common subset. Semantic constraints remain locally checked.

    Unsupported open dictionaries, recursive unions and combinators fall back to
    the original prompt; never silently change their contract into an empty object.
    """
    definitions = schema.get('$defs', {})
    nodes = 0
    def visit(value, refs=()):
        nonlocal nodes
        nodes += 1
        if not isinstance(value, dict) or nodes > 400 or len(refs) > 8: raise ValueError()
        if '$ref' in value:
            ref = value['$ref']
            if not ref.startswith('#/$defs/') or ref in refs: raise ValueError()
            return visit(definitions[ref.removeprefix('#/$defs/')], (*refs, ref))
        if any(key in value for key in ('oneOf', 'allOf', 'not', 'if', 'patternProperties')): raise ValueError()
        result = {key: value[key] for key in ('type', 'enum', 'description') if key in value}
        if 'const' in value: result['enum'] = [value['const']]
        if 'anyOf' in value: result['anyOf'] = [visit(item, refs) for item in value['anyOf']]
        if value.get('type') == 'object':
            if value.get('additionalProperties') is not False or not value.get('properties'): raise ValueError()
            result.update(properties={key: visit(item, refs) for key, item in value['properties'].items()},
                          required=list(value['properties']), additionalProperties=False)
        if value.get('type') == 'array': result['items'] = visit(value['items'], refs)
        if not result or not any(key in result for key in ('type', 'anyOf', 'enum')): raise ValueError()
        return result
    try:
        result = visit(schema)
        return result if result.get('type') == 'object' and len(json.dumps(result)) <= 24000 else None
    except (ValueError, KeyError, TypeError, RecursionError): return None


def adaptation(provider, model, schema=None, reasoning=None):
    info = capabilities(provider, model)
    if reasoning is not None and reasoning not in info['reasoning_values']:
        raise AuthFailure('当前模型不支持所选思考强度，未发送。')
    subset = schema_subset(schema) if schema and info['structured_output'] != 'prompt' else None
    parameters = {}
    if subset:
        if info['structured_output'] == 'messages_schema':
            parameters['output_config'] = {'format': {'type': 'json_schema', 'schema': subset}}
        else:
            parameters['response_format'] = {'type': 'json_schema', 'json_schema':
                                              {'name': 'inkrealm_result', 'strict': True, 'schema': subset}}
    if reasoning is not None: parameters['reasoning_effort'] = reasoning
    return {**info, 'parameters': parameters, 'native_schema': bool(subset)}


def check_context(info, input_bound, output_limit):
    limit = info['context_tokens']
    if limit and input_bound + output_limit + 1024 > limit:
        raise AuthFailure('本次材料超过该模型的安全容量，请减少选用材料或换用更大容量的模型。未发送、未截断。')


def request_input_bound(request):
    """Local, conservative preview including possible native schema overhead.

    Model identities can occur on multiple routes, so use the largest reviewed
    schema envelope before a connection is chosen. No remote counting/upload.
    """
    base = len(request.encoded.encode('utf-8'))
    body = request.body
    try: schema = json.loads(body.get('instructions', '').rsplit('\n\n输出契约：\n', 1)[1])
    except (IndexError, ValueError): return base
    overhead = [len(json.dumps(adaptation(provider, model, schema)['parameters'], ensure_ascii=False).encode('utf-8'))
                for provider, model in REVIEWED if model == body['model']]
    return base + max(overhead, default=0)

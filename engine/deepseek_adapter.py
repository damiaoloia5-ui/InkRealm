"""DeepSeek Responses wire profile; no OAuth tokens or provider fallback."""
from engine.deepseek_provider import BASE_URL, ADAPTER_PROFILE, RESPONSES_MODELS
from engine.model_adapter import TextRequest, SubscriptionTextAdapter, failure
from engine.subscription import AuthFailure


class DeepSeekRequest(TextRequest):
    @classmethod
    def from_text(cls,request,output_limit):
        original=TextRequest.create(request.body).body
        if type(output_limit) is not int or output_limit<1:raise AuthFailure('API 输出上限无效。')
        body={key:value for key,value in original.items() if key!='store'}
        # DeepSeek treats developer as user. Only application-owned developer
        # instructions are promoted; reference/user messages stay byte-identical.
        body['input']=[{**item,'role':'system' if item['role']=='developer' else item['role']} for item in body['input']]
        body['max_output_tokens']=min(output_limit,8192)
        body['reasoning']={'effort':'none'}
        return cls.create(body)

    @classmethod
    def create(cls,body):
        if not isinstance(body,dict) or set(body)-{'model','input','instructions','stream','max_output_tokens','reasoning'}:
            raise AuthFailure('API 文本请求包含未支持参数。')
        if body.get('model') not in RESPONSES_MODELS or body.get('reasoning')!={'effort':'none'}:
            raise AuthFailure('该模型或推理模式尚未支持当前 API 文本适配。')
        limit=body.get('max_output_tokens')
        if type(limit) is not int or not 1<=limit<=8192:raise AuthFailure('API 输出上限必须为 1–8192 token。')
        inputs=body.get('input')
        if not isinstance(inputs,list) or any(not isinstance(item,dict) or item.get('role')=='developer' for item in inputs):
            raise AuthFailure('API 消息角色无效。')
        canonical={key:value for key,value in body.items() if key not in ('reasoning','max_output_tokens')}
        canonical['input']=[{**item,'role':'developer' if item.get('role')=='system' else item.get('role')} for item in inputs]
        canonical['store']=False
        TextRequest.create(canonical)
        import json
        encoded=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
        if len(encoded.encode('utf-8'))>2_000_000:raise AuthFailure('API 请求超过输入上限。')
        # Validation above covers every text byte. Numeric generation parameters
        # are not prompt input; keep the existing conservative UTF-8 input estimate.
        return cls(encoded)


class DeepSeekTextAdapter(SubscriptionTextAdapter):
    endpoint=BASE_URL+'/responses'
    adapter_profile=ADAPTER_PROFILE
    request_type=DeepSeekRequest

    @staticmethod
    def failure(_error=None,status=None,shape=None):
        result=failure(None,status,shape)  # Provider error bodies may echo credentials.
        if status==402:
            result.update(category='payment_required',pause=True,message='API 额度不足或需要付费，请检查官方账户后再决定是否继续。')
        return result

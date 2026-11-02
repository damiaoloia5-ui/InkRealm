let token = '';
const byId = id => document.getElementById(id);
const show = id => { ['login','mfa','dashboard'].forEach(key => byId(key).hidden = key !== id); for (const key of ['content-tools','release-tools','privacy-tools','improvement-tools']) byId(key).hidden = id !== 'dashboard'; };
function message(text) { byId('status').textContent = text; }
function clearWorkspace() {
  for (const id of ['results','enroll-uri','notice-list','notice-preview-text','community-list','release-list','feedback-list','samples-list','metrics-list','improvement-cases','improvement-rules','improvement-development','improvement-holdout','evaluation-candidate','comparison-fields','evaluation-reports','rule-release-list']) byId(id).replaceChildren();
  document.querySelectorAll('form').forEach(form=>form.reset());
  document.querySelectorAll('details').forEach(details=>details.open=false);
  byId('community-preview').removeAttribute('src');
  noticeRevision=0;communityRevision=0;communityImage='';
  improvementState=undefined;
}
async function api(path, method='GET', body) {
  const sessionToken=token;
  const response = await fetch('/v1'+path,{method,headers:{...(body?{'Content-Type':'application/json'}:{}),...(token?{'Authorization':'Bearer '+token}:{})},body:body?JSON.stringify(body):undefined,credentials:'omit'});
  const result = await response.json();
  if(token!==sessionToken) throw new Error('登录状态已改变，请重新操作。');
  if(!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '操作未完成，请稍后重试。');
  return result;
}
function bind(id, action) {
  byId(id).addEventListener(byId(id).tagName === 'FORM' ? 'submit' : 'click',async event=>{
    event.preventDefault();const controls=byId(id).tagName==='FORM'?[...byId(id).querySelectorAll('button')]:[byId(id)];
    controls.forEach(button=>button.disabled=true);
    try { await action(); } catch(error) { message(error instanceof Error ? error.message : '操作失败。'); }
    finally { controls.forEach(button=>button.disabled=false); }
  });
}
bind('login-form',async()=>{const password=byId('password').value;byId('password').value='';const result=await api('/accounts/login','POST',{email:byId('email').value,password});token=result.token;byId('logout').hidden=false;if(!result.requires_mfa){message('此账号没有管理角色。');return;}show('mfa');message('请输入验证器动态验证码。');});
bind('mfa-form',async()=>{const code=byId('code').value;byId('code').value='';await api('/me/mfa','POST',{code});byId('enroll-uri').textContent='';show('dashboard');message('验证成功。');});
bind('enroll-form',async()=>{const password=byId('enroll-password').value;byId('enroll-password').value='';const result=await api('/me/mfa/enroll','POST',{password});byId('enroll-uri').textContent=result.provisioning_uri;message('请绑定验证器，再输入验证码。');});
const labels={id:'账号编号',email:'邮箱',verified:'邮箱已验证',disabled:'账号已停用',roles:'管理角色',revision:'权限版本',sequence:'记录编号',actor:'操作人编号',action:'操作',object_id:'对象编号',outcome:'结果',created:'时间'};
const roleNames={operations:'运营',support:'客服',quality:'质量评审',publisher:'版本发布',administrator:'系统管理'};
function readable(key,value){if(key==='roles'){try{return JSON.parse(value).map(x=>roleNames[x]||'未知角色').join('、')||'普通用户';}catch{return '角色信息无法读取';}}if(key==='verified'||key==='disabled')return value?'是':'否';if(key==='created')return new Date(value*1000).toLocaleString();if(key==='outcome')return value==='ok'?'已完成':'未完成';return String(value);}
function rows(items) { byId('results').replaceChildren();for(const item of items){const article=document.createElement('article');for(const [key,value] of Object.entries(item)){const p=document.createElement('p');p.textContent=(labels[key]||'其他信息')+'：'+readable(key,value);article.append(p);}byId('results').append(article);}if(!items.length)byId('results').textContent='暂时没有记录。'; }
bind('accounts',async()=>rows((await api('/admin/accounts')).items));
bind('audit',async()=>rows((await api('/admin/audit')).items));
bind('backup',async()=>{const result=await api('/admin/backups','POST');message('加密备份已创建，编号：'+result.id);});
bind('roles-form',async()=>{const roles=[...byId('roles').selectedOptions].map(option=>option.value);await api('/admin/accounts/'+encodeURIComponent(byId('user-id').value)+'/roles','PUT',{roles});message('角色已保存，该账号需重新登录。');});
bind('logout',async()=>{try{const sessions=await api('/me/sessions');const current=sessions.items.find(item=>item.current);if(current)await api('/me/sessions/'+current.id,'DELETE');}finally{token='';clearWorkspace();byId('logout').hidden=true;show('login');message('已清除本页登录状态。网络失败时可在设备管理中撤销服务器会话。');}});

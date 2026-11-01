const params = new URLSearchParams(location.hash.slice(1));
const purpose = params.has('verify') ? 'verify' : 'reset';
let token = params.get(purpose);
history.replaceState(null, '', location.pathname);
const form = document.querySelector('#action');
const status = document.querySelector('#status');
const button = document.querySelector('#submit');
if (!token || token.length > 256) { form.hidden = true; status.textContent = '链接无效，请从最新收到的邮件打开。'; }
if (purpose === 'reset') {
  document.querySelector('h1').textContent = '重新设置账号密码';
  document.querySelector('#password-label').hidden = false;
  document.querySelector('#password').required = true;
  button.textContent = '确认重置密码';
}
form.addEventListener('submit', async event => {
  event.preventDefault(); button.disabled = true;
  const password = document.querySelector('#password').value;
  document.querySelector('#password').value = '';
  try {
    const response = await fetch(purpose === 'verify' ? '/v1/accounts/verify' : '/v1/accounts/password/reset', {
      method: 'POST', credentials: 'omit', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(purpose === 'verify' ? {token} : {token, password})
    });
    if (!response.ok) throw new Error();
    token = null; form.hidden = true; status.textContent = '已完成，请返回墨境软件登录。';
  } catch { status.textContent = '未能完成，链接可能过期或已使用。请重新申请邮件，或稍后再试。'; }
  finally { button.disabled = false; }
});

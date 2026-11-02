const groups = document.querySelector('#groups');
const status = document.querySelector('#status');
const button = document.querySelector('#refresh');
let expiryTimer;
async function refresh() {
  clearTimeout(expiryTimer); groups.replaceChildren(); button.disabled = true;
  try {
    const response = await fetch('/v1/public/community', {cache:'no-store', credentials:'omit'});
    if (!response.ok) throw new Error();
    const data = await response.json();
    for (const [index,item] of data.items.entries()) {
      const article = document.createElement('article');
      const title = document.createElement('h2'); title.textContent = item.name + (index ? '（备用）' : '');
      const description = document.createElement('p'); description.textContent = item.purpose;
      const image = document.createElement('img'); image.alt = item.name + '当前群码';
      image.src = '/v1/public/community/'+encodeURIComponent(item.id)+'/'+item.revision+'/image';
      image.addEventListener('error', () => { image.remove(); status.textContent = '此群码刚刚更新或已停用，请刷新。'; });
      const time = document.createElement('p'); time.textContent = '管理员标注到期：'+new Date(item.expires_at*1000).toLocaleString();
      article.append(title,description,image,time); groups.append(article);
    }
    status.textContent = data.items.length ? '已获取最新群入口。' : '群入口正在更新，暂时没有可用群码，请稍后刷新。';
    if (data.items.length) {
      const seconds = Math.max(0,Math.min(...data.items.map(x => x.expires_at))-data.server_time);
      expiryTimer = setTimeout(() => { groups.replaceChildren(); status.textContent = '显示的群码已到标注有效期，请刷新获取新入口。'; }, Math.min(seconds*1000,2147483647));
    }
  } catch { groups.replaceChildren(); status.textContent = '暂时无法检查群码。为避免展示过期图片，请联网后再刷新。'; }
  finally { button.disabled = false; }
}
button.addEventListener('click', refresh);
document.addEventListener('visibilitychange', () => { if (!document.hidden) void refresh(); });
void refresh();

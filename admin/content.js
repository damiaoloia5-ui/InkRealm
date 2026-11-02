// This script shares only the in-memory authenticated api helper from app.js.
const toISO = id => new Date(byId(id).value).toISOString();
const localTime = value => { const d = new Date(value); return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16); };
let noticeRevision = 0;
let communityRevision = 0;
let communityImage = '';
function contentList(items, type) {
  const target=byId(type+'-list');target.replaceChildren();
  for(const item of items){
    const button=document.createElement('button');
    button.textContent=type==='notice'?item.notice.title+' · '+item.state:item.name+' · '+(item.expires_in_hours<=48?'即将到期/已到期':'有效期内')+' · '+item.state;
    button.addEventListener('click',()=>{
      if(type==='notice'){
        const n=item.notice; noticeRevision=n.revision;byId('notice-id').value=n.id;
        for(const [id,key] of [['notice-title','title'],['notice-summary','summary'],['notice-body','body_text'],['notice-kind','kind']])byId(id).value=n[key];
        byId('notice-release').value=n.release_id||'';byId('notice-correction').checked=n.important_correction;
        byId('notice-start').value=localTime(n.published_at);byId('notice-end').value=localTime(n.expires_at);byId('notice-state').value=item.state;
      }else{
        communityRevision=item.revision;communityImage=item.image_base64;
        byId('community-id').value=item.id;byId('community-name').value=item.name;byId('community-purpose').value=item.purpose;
        byId('community-end').value=localTime(item.expires_at*1000);byId('community-priority').value=item.priority;byId('community-state').value=item.state;
        byId('community-scanned').checked=false;byId('community-preview').src='data:image/png;base64,'+communityImage;
      }
      message('已载入当前版本。修改编号前请点击新建，避免覆盖其他记录。');
    });target.append(button);
  }
}
bind('notice-list-refresh',async()=>contentList((await api('/admin/announcements')).items,'notice'));
bind('notice-new',async()=>{byId('notice-form').reset();noticeRevision=0;byId('notice-id').value=crypto.randomUUID().replaceAll('-','');message('已开始新公告。');});
bind('notice-preview',async()=>{byId('notice-preview-text').textContent=byId('notice-title').value+'\n\n'+byId('notice-summary').value+'\n\n'+byId('notice-body').value;});
bind('notice-form',async()=>{
  const id=byId('notice-id').value;const result=await api('/admin/announcements/'+encodeURIComponent(id),'PUT',{
    expected_revision:noticeRevision,state:byId('notice-state').value,notice:{id,revision:noticeRevision+1,kind:byId('notice-kind').value,
      title:byId('notice-title').value,summary:byId('notice-summary').value,body_text:byId('notice-body').value,
      published_at:toISO('notice-start'),expires_at:toISO('notice-end'),release_id:byId('notice-release').value||null,important_correction:byId('notice-correction').checked}
  });noticeRevision=result.revision;message('公告已保存。预约内容会在指定时间后公开。');
});
bind('notice-history',async()=>{const result=await api('/admin/content/notice/'+encodeURIComponent(byId('notice-id').value)+'/history');byId('notice-preview-text').textContent=JSON.stringify(result.items,null,2);});
bind('community-list-refresh',async()=>contentList((await api('/admin/community')).items,'community'));
bind('community-new',async()=>{byId('community-form').reset();communityRevision=0;communityImage='';byId('community-id').value=crypto.randomUUID().replaceAll('-','');byId('community-preview').removeAttribute('src');message('请上传新群码并试扫。');});
byId('community-file').addEventListener('change',async event=>{
  const file=event.target.files[0];if(!file)return;
  if(file.size>300000||!['image/png','image/jpeg'].includes(file.type)){message('请选择小于 300 KB 的 PNG 或 JPG。');return;}
  const sessionToken=token;
  const reader=new FileReader();reader.onload=()=>{if(token!==sessionToken)return;communityImage=String(reader.result).split(',')[1];byId('community-preview').src=String(reader.result);byId('community-scanned').checked=false;};reader.readAsDataURL(file);
});
bind('community-form',async()=>{
  const scanned=byId('community-scanned').checked;const result=await api('/admin/community/'+encodeURIComponent(byId('community-id').value),'PUT',{
    expected_revision:communityRevision,name:byId('community-name').value,purpose:byId('community-purpose').value,
    state:byId('community-state').value,expires_at:toISO('community-end'),verified_at:scanned?new Date().toISOString():null,
    scanned_confirmed:scanned,priority:Number(byId('community-priority').value),image_base64:communityImage
  });communityRevision=result.revision;message('群入口已保存。原固定二维码无需更换。');
});

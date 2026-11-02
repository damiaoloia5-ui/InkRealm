bind('release-refresh',async()=>{
  const result=await api('/admin/releases');const target=byId('release-list');target.replaceChildren();
  for(const item of result.items){
    const article=document.createElement('article'),title=document.createElement('h3'),notes=document.createElement('p');
    const stateNames={draft:'草稿',published:'已发布',paused:'暂停分发',withdrawn:'已撤回'};
    title.textContent=item.envelope.signed.version+' · '+(stateNames[item.state]||item.state);
    notes.textContent=item.envelope.signed.notes;
    const label=document.createElement('label');label.textContent='试装、恢复或暂停原因记录';
    const evidence=document.createElement('textarea');evidence.maxLength=1000;evidence.value=item.evidence;label.append(evidence);
    const reviewed=document.createElement('input');reviewed.type='checkbox';
    const confirm=document.createElement('label');confirm.append(reviewed,document.createTextNode('已检查签名、试装和恢复结果，按单人复核发布'));
    article.append(title,notes,label,confirm);
    for(const [state,text] of [['published','发布'],['paused','暂停分发'],['withdrawn','撤回版本']]){
      const button=document.createElement('button');button.textContent=text;button.disabled=item.state==='withdrawn';
      button.addEventListener('click',async()=>{
        button.disabled=true;
        try{const saved=await api('/admin/releases/'+encodeURIComponent(item.id),'PUT',{expected_revision:item.revision,state,reviewed:reviewed.checked,evidence:evidence.value});item.revision=saved.revision;item.state=state;title.textContent=item.envelope.signed.version+' · '+stateNames[state];message('发布状态已保存。撤回不会远程删除用户已安装的程序。');}
        catch(error){message(error.message||'操作未完成。');}
        finally{button.disabled=item.state==='withdrawn';}
      });article.append(button);
    }
    target.append(article);
  }
  if(!result.items.length)target.textContent='还没有通过离线签名并暂存的版本。';
});

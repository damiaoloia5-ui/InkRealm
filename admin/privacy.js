const evidenceNames={book_title:'书名',book_blurb:'简介',outline:'大纲',scene_outline:'细纲',prose:'正文',source_outline:'拆书',world_workshop:'世界与剧情'};
bind('feedback-refresh',async()=>{
  const result=await api('/admin/feedback');const target=byId('feedback-list');target.replaceChildren();
  for(const item of result.items){
    const article=document.createElement('article');const title=document.createElement('h3');title.textContent=(evidenceNames[item.content.feature_id]||'其他')+' · '+item.id;
    const body=document.createElement('p');body.textContent=item.content.message;article.append(title,body);
    for(const reply of item.content.replies||[]){const p=document.createElement('p');p.textContent='已有回复：'+reply.text;article.append(p);}
    const form=document.createElement('form');const state=document.createElement('select');
    for(const [value,label] of Object.entries({in_progress:'正在处理',needs_info:'需要用户补充说明',resolved:'已处理'})){const option=document.createElement('option');option.value=value;option.textContent=label;state.append(option);}
    state.setAttribute('aria-label','处理状态');const input=document.createElement('textarea');input.required=true;input.maxLength=2000;input.setAttribute('aria-label','回复内容');
    const button=document.createElement('button');button.textContent='保存状态与回复';form.append(state,input,button);
    form.addEventListener('submit',async e=>{e.preventDefault();button.disabled=true;try{await api('/admin/feedback/'+item.id,'PUT',{expected_revision:item.revision,state:state.value,message:input.value});message('已保存，请刷新列表。');}catch(error){message(String(error));button.disabled=false;}});
    article.append(form);target.append(article);
  }
  if(!result.items.length)target.textContent='暂无反馈。';
});
bind('samples-refresh',async()=>{
  const result=await api('/admin/samples');const target=byId('samples-list');target.replaceChildren();
  for(const item of result.items){const article=document.createElement('article');const h=document.createElement('h3');h.textContent=(evidenceNames[item.content.feature_id]||'其他')+' · '+item.id;article.append(h);
    for(const [key,label] of Object.entries({input_text:'输入',output_text:'结果',edited_text:'作者修改',context_text:'必要说明'})){const p=document.createElement('p');p.textContent=label+'：'+item.content[key];article.append(p);}target.append(article);}
  if(!result.items.length)target.textContent='暂无获准样例。';
});
bind('metrics-refresh',async()=>{const result=await api('/admin/metrics');const target=byId('metrics-list');target.replaceChildren();const note=document.createElement('p');note.textContent=result.meaning;target.append(note);for(const item of result.items){const p=document.createElement('p');p.textContent=(evidenceNames[item.feature_id]||'其他')+' · '+({completed:'操作完成',failed:'未完成',cancelled:'取消',candidate_adopted:'采纳方案',adoption_reverted:'撤销采纳',prose_accepted:'接受正文'}[item.outcome]||'未知结果')+' · 软件 '+item.app_version+' / 规则 '+item.rule_version+'：'+item.count+' 次';target.append(p);}});

async page => {
  // Continue after browser_smoke.js. Account states below are UI fixtures, never real OAuth.
  const button = name => page.getByRole('button', {name, exact:true});
  const state = {state:'authorized', eligible:true, message:'离线界面夹具 · 账户未实测',
    allocation:'unknown', api_fallback:false, active_id:'fixture-a',
    profiles:[{id:'fixture-a',label:'测试账户甲',state:'authorized'},{id:'fixture-b',label:'测试账户乙',state:'authorized'}],
    models:[], usage_policy:{configured:false,pending:[]}};
  const mutations=[];
  await page.route('**/connection**', async route => {
    const path = route.request().url().replace(/^https?:\/\/[^/]+/, '').split('?')[0];
    if (path === '/connection') return route.fulfill({json:state});
    const body = route.request().postDataJSON();
    mutations.push(path);
    if (path === '/connection/models') state.models=[{id:'fixture-model',name:'离线测试模型'}];
    else if (path === '/connection/budget') state.usage_policy={configured:true,mode:body.mode,max_calls:body.max_calls,calls_used_or_reserved:0,input_tokens_used_or_reserved:0,paused:false,pending:[]};
    else if (path === '/connection/select') { state.active_id=body.profile_id;state.models=[];state.usage_policy={configured:false,pending:[]}; }
    else if (path === '/connection/resolve-interrupted') { if(body.approved!==true) throw new Error('missing explicit interrupted acknowledgement');state.usage_policy.pending=[]; }
    else throw new Error('unexpected network mutation: '+path);
    return route.fulfill({json:state});
  });
  await page.setViewportSize({width:1024,height:768});
  await button('模型连接').click();
  await page.getByLabel('已保存的账户').waitFor();
  await button('查询可用模型').click();
  if (!await button('发送固定短测试').isDisabled()) throw new Error('dispatch before consent and budget');
  await page.getByRole('checkbox').check();
  await page.getByLabel('本轮调用上限').fill('3');
  await page.getByLabel('用量策略').selectOption('strict_plan_only');
  await button('设置本地预算').click();
  if (!await button('发送固定短测试').isDisabled()) throw new Error('strict mode enabled without guarantee');
  await page.getByLabel('用量策略').selectOption('subscription');
  await button('开始新的本地预算').click();
  await page.waitForFunction(() => [...document.querySelectorAll('button')].some(el => el.textContent.trim() === '发送固定短测试' && !el.disabled));
  state.usage_policy.pending=[{id:'fixture-call',model:'离线测试模型',state:'dispatched',created_at:0}];
  await button('确认中断用量未知，不重发').waitFor();
  if (!await button('发送固定短测试').isDisabled()) throw new Error('pending unknown call ignored');
  await button('确认中断用量未知，不重发').click();
  await page.getByLabel('已保存的账户').selectOption('fixture-b');
  if (!await button('发送固定短测试').isDisabled()) throw new Error('new account reused old model or budget');
  if (await page.getByLabel('账户返回的模型').inputValue()) throw new Error('stale model still selected');
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)) throw new Error('connection panel overflow');
  await page.getByRole('dialog').evaluate(el=>el.scrollTop=0);
  await page.screenshot({path:'output/playwright/connections-1024.png',fullPage:true});
  await button('关闭连接设置').click();
  await page.unroute('**/connection**');
  return {passed:['consent and budget gate','strict mode blocks','explicit subscription budget','pending call blocks','interruption acknowledged','account clears models and budget','1024 layout'],mutations,realAccount:false,realInference:false};
}

async (page) => {
  const button = name => page.getByRole('button', {name, exact:true});
  const checks = [];
  await page.setViewportSize({width:1440,height:1000});
  await button('开发配对').click();
  await page.getByLabel('回环地址').fill('http://127.0.0.1:49783');
  await page.getByLabel('临时会话').fill('fixture-session-browser-only');
  await button('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();
  await button('灵感与规划').click();
  await page.waitForFunction(() => { const status=document.querySelector('.planning-save-status'); return status && status.textContent!=='正在处理…'; });
  if (await button('建立作品资料库').count()) {
    await page.screenshot({path:'output/playwright/planning-welcome.png'});
    await button('建立作品资料库').click();
  }
  const title = '旧宅来信 · 规划验收 ' + Date.now();
  await page.getByLabel('新作品书名').fill(title);
  await button('建立作品').click();
  await page.getByLabel('规划标题').waitFor();
  await page.getByLabel('为谁写这个故事').fill('喜欢悬疑和亲情冲突的读者');
  for (const [label,text] of [
    ['方向名称','回来的人'],['一个具体的前提','甲在替父亲偿债时，收到父亲寄来的信。'],
    ['读者为什么愿意追下去','在追查债务的过程中，重新理解一个熟悉的人。'],
    ['人物之间真正争夺什么','甲想得到真相，母亲想保住这封信之外的家。'],
    ['选择会让谁付出什么代价','去救父亲意味着承认，母亲多年来一直在隐瞒。']]) await page.getByLabel(label).fill(text);
  await button('选作故事方向').click();
  await button('添加事件弧').click();
  await page.getByLabel('事件弧名称').fill('信从旧宅来');
  await page.getByLabel('连贯总纲').fill('甲藏起来信，试探母亲。母亲要烧掉它，甲却第一次向她撒谎，独自回到旧宅。');
  await page.getByLabel('改变人物选择的转折（一行一个）').fill('母亲认出笔迹，却否认认识寄信人。');
  await button('添加近期章纲').click();
  await page.getByLabel('章节标题').fill('信的背面');
  const original='甲试探母亲，没有得到答案，只在她烧信前看清了信封背面的地址。';
  await page.getByLabel('这一章发生的变化').fill(original);
  await page.getByLabel('动作、对话意图与心理转折（一行一个）').fill('甲问寄信人是谁，母亲转而追问债款；争吵把两人的怀疑推到明处。');
  await page.getByLabel('不能丢的约定（一行一条）').fill('第一章不揭示父亲的真实身份。');
  if (!await button('返回书库').isDisabled()) throw new Error('dirty navigation not protected');
  await page.getByLabel('这一章发生的变化').dispatchEvent('compositionstart');
  if (!await button('保存为候选').isDisabled()) throw new Error('IME save not guarded');
  await page.getByLabel('这一章发生的变化').dispatchEvent('compositionend');
  checks.push('manual structured plan and IME/navigation protection');
  let lost = true;
  const saveIds=[];
  await page.route('**/workspace/projects/*/branches/*/plans', async route => {
    if(route.request().method() !== 'POST') return route.continue();
    saveIds.push(route.request().postDataJSON().version_id);
    if(lost) {lost=false; await route.fetch(); await route.abort('failed');}
    else await route.continue();
  });
  await button('保存为候选').click();
  await page.getByRole('alert').waitFor();
  if(await page.getByLabel('这一章发生的变化').inputValue()!==original) throw new Error('lost ack erased input');
  await button('保存为候选').click();
  await page.getByText('候选已保存；选用后才会成为当前规划。',{exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('.planning-save-status')?.textContent==='候选已保存');
  if(saveIds.length!==2 || saveIds[0]!==saveIds[1]) throw new Error('save retry identity changed');
  await page.unroute('**/workspace/projects/*/branches/*/plans');
  if(await page.locator('.planning-history button').count()!==1) throw new Error('duplicate version after lost ack');
  await button('选用此规划').click();
  await button('当前选用').waitFor();
  checks.push('real server lost-ack retry and explicit selection');
  await button('连读').click();
  if(!(await page.locator('.planning-reading pre').textContent()).includes(original)) throw new Error('read view mismatch');
  await page.screenshot({path:'output/playwright/planning-reading.png'});
  await button('结构').click();
  await page.getByLabel('这一章发生的变化').fill('甲坦白已经收到信，母亲却拒绝承认那个地址。');
  await button('保存为候选').click();
  await page.getByText('候选已保存；选用后才会成为当前规划。',{exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('.planning-save-status')?.textContent==='候选已保存');
  await page.locator('.planning-history button').filter({hasText:'版本 1'}).click();
  await page.getByText('正在查看已保存版本；修改会另存新候选。',{exact:true}).waitFor();
  if(await page.getByLabel('这一章发生的变化').inputValue()!==original) throw new Error('old version changed');
  checks.push('same-source read view and immutable history');
  await button('再想一个方向').click();
  await button('移除这个未选方向').click();
  await button('放弃未保存修改').click();
  await button('返回书库').click();
  if(!await button('灵感与规划').evaluate(el=>el===document.activeElement)) throw new Error('return focus lost');
  await button('灵感与规划').click();
  await button(title).click();
  if(await page.getByLabel('这一章发生的变化').inputValue()!==original) throw new Error('selected plan not restored');
  checks.push('reopen selected version and keyboard focus');
  const unsaved=original+'未保存的作者补充。';
  await page.getByLabel('这一章发生的变化').fill(unsaved);
  await page.route('**/workspace/projects/*/branches/*/plans', async route => {
    if(route.request().method()==='POST') await route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({detail:'测试注入：规划版本已变化'})});
    else await route.continue();
  });
  await button('保存为候选').click();
  await page.getByRole('alert').waitFor();
  await button('刷新版本状态（保留输入）').click();
  await page.getByText('版本状态已刷新，当前输入已保留。请复核后再保存或选用。',{exact:true}).waitFor();
  if(await page.getByLabel('这一章发生的变化').inputValue()!==unsaved) throw new Error('refresh discarded local edits');
  await page.unroute('**/workspace/projects/*/branches/*/plans');
  await button('放弃未保存修改').click();
  checks.push('conflict recovery preserves local text');
  await page.setViewportSize({width:1024,height:900});
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)) throw new Error('1024 overflow');
  await page.screenshot({path:'output/playwright/planning-1024.png',animations:'disabled'});
  await page.setViewportSize({width:720,height:900});
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)) throw new Error('720 overflow');
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.waitForFunction(()=>getComputedStyle(document.querySelector('.planning-sheet')).animationName==='none');
  await page.screenshot({path:'output/playwright/planning-720.png',animations:'disabled'});
  checks.push('responsive layout and reduced-motion fallback');
  return {passed:checks};
}

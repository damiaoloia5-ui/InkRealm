async(page)=>{
  const b=name=>page.getByRole('button',{name,exact:true});const input=(name,role='textbox')=>page.getByRole(role,{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53412');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('资料接入测试').click();await b('作品资料').click();
  await page.getByRole('button',{name:/合成作品 · 查看快照/}).click();await input('资料章节','combobox').selectOption({index:1});await b('读取快照正文').click();
  await page.getByText('研究选段与案例库',{exact:true}).click();
  if(await b('授权选段研究实验').isEnabled())throw new Error('research auth lacks consent');
  await input('研究模型','combobox').selectOption('fixture-model');
  await page.getByLabel(/允许本作品研究实验，最多两次调用/).check();await b('授权选段研究实验').click();await page.getByText('研究实验授权已保存，尚未调用模型。',{exact:true}).waitFor();
  await b('准备选段研究').click();await page.getByText('选段与来源权限已核对，尚未派发。',{exact:true}).waitFor();
  await input('研究问题').fill('检查选段中具体行动的作用');if(await b('确认开始选段分析').isEnabled())throw new Error('changed research question kept old scope');
  await b('准备选段研究').click();await b('确认开始选段分析').click();await page.getByText(/运行状态：completed；当前来源和授权仍有效/).waitFor();
  await page.getByText('反例：不能规定所有题材都用相同格式',{exact:true}).waitFor();checks.push('bounded source preparation, explicit model call and checked observation/inference/counterexample');
  if(await b('保存所选案例版本').isEnabled())throw new Error('case saved without review');
  await page.getByLabel('接受案例 case-a',{exact:true}).check();await input('案例回读说明').fill('核对合成选段，保留题材边界，不宣称阅读效果');
  await page.getByLabel('已核对原文、题材边界和反例，接受所选案例',{exact:true}).check();await b('保存所选案例版本').click();await page.getByText('案例版本已保存，原文和正式稿均未改动。',{exact:true}).waitFor();
  await page.getByText('案例版本（1）',{exact:true}).waitFor();checks.push('selected-case author acceptance creates immutable release');
  await b('正文').click();await b('作品资料').click();await page.getByText('研究选段与案例库',{exact:true}).click();
  await input('研究调用记录','combobox').selectOption({index:1});await b('恢复研究结果').click();await page.getByLabel('接受案例 case-a',{exact:true}).waitFor();
  await page.locator('summary').filter({hasText:/ · 可用 · 1 条案例/}).click();await page.getByRole('button',{name:/停用案例版本 /}).click();await input('案例停用原因').fill('合成验收撤回');
  await page.getByLabel('确认停用该案例版本，保留历史记录',{exact:true}).check();await b('确认停用案例').click();await page.getByText('案例版本已停用，历史内容保留。',{exact:true}).waitFor();
  await page.locator('summary').filter({hasText:/ · 已停用 · 1 条案例/}).waitFor();checks.push('saved result recovery and release withdrawal retain readable history');
  for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('cases overflow');await page.screenshot({path:`output/playwright/research-cases-${width}.png`,fullPage:true});}
  checks.push('wide and narrow layout');return {checks};
}

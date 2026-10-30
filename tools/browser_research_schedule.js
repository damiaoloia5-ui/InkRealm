async(page)=>{
  const b=name=>page.getByRole('button',{name,exact:true});const input=(name,role='textbox')=>page.getByRole(role,{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53411');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('资料接入测试').click();await b('作品资料').click();
  await page.getByText('定期收集作品资料',{exact:true}).click();
  if(await page.getByLabel('启用每周资料收集',{exact:true}).isChecked())throw new Error('schedule unexpectedly enabled');
  if(await b('保存定期收集计划').isEnabled())throw new Error('save enabled without confirmation');
  await input('OpenNovel 书库路径').fill('D:/AIProjects/InkRealm/.cache/research-schedule-browser/书库 with spaces.db');await b('读取来源目录').click();
  await input('来源作品','combobox').selectOption({index:1});await page.getByLabel('我有权将选定正文用于本地研究',{exact:true}).check();
  await b('将上方所选作品加入定期书单').click();await page.getByLabel('启用每周资料收集',{exact:true}).check();
  await page.getByLabel('确认定期书单、使用范围、时间和预算',{exact:true}).check();await input('新增或改稿章节预算','spinbutton').fill('50');
  if(await b('保存定期收集计划').isEnabled())throw new Error('budget edit retained consent');
  await page.getByLabel('确认定期书单、使用范围、时间和预算',{exact:true}).check();await b('保存定期收集计划').click();await page.getByText('定期收集计划已启用。',{exact:true}).waitFor();
  checks.push('disabled default, selected source permissions and confirmation invalidation');
  await b('检查到期任务').click();await page.getByText('已保存资料（1）',{exact:true}).waitFor();
  const row=page.locator('summary').filter({hasText:/\d{4}-\d{2}-\d{2} · 资料已保存/});await row.click();
  await page.getByText(/local-book · 资料已保存 · 已尝试 1 次/).waitFor();
  await b('检查到期任务').click();await page.getByText('已保存资料（1）',{exact:true}).waitFor();
  await page.getByText(/新增或改稿 2 章，正文未变 0 章/).waitFor();
  checks.push('due collection uses real local source and duplicate check preserves one snapshot');
  await b('正文').click();await b('作品资料').click();await page.getByText('定期收集作品资料',{exact:true}).click();
  if(!await page.getByLabel('启用每周资料收集',{exact:true}).isChecked())throw new Error('schedule lost on reload');
  await page.getByLabel('启用每周资料收集',{exact:true}).uncheck();await page.getByLabel('确认定期书单、使用范围、时间和预算',{exact:true}).check();await b('保存定期收集计划').click();
  await page.getByText('定期收集计划已关闭。',{exact:true}).waitFor();if(await b('检查到期任务').isEnabled())throw new Error('disabled schedule runnable');
  await page.locator('summary').filter({hasText:/\d{4}-\d{2}-\d{2} · 资料已保存/}).click();
  checks.push('persisted plan/history reopen and explicit disable');
  for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('schedule overflow');await page.screenshot({path:`output/playwright/research-schedule-${width}.png`,fullPage:true});}
  checks.push('wide and narrow layout');return {checks};
}

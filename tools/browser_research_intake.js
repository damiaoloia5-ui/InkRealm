async(page)=>{
  const b=name=>page.getByRole('button',{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:65492');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('资料桥接验收').click();await b('作品资料').click();
  await page.getByLabel('OpenNovel 书库路径',{exact:true}).fill('D:/AIProjects/InkRealm/.cache/opennovel-bridge-fixture/library.db');await b('读取来源目录').click();
  await page.getByRole('combobox',{name:'来源作品',exact:true}).selectOption({index:1});
  if(await b('保存资料快照').isEnabled())throw new Error('capture enabled without confirmation');
  await page.getByLabel('确认选定作品和使用范围，保存当前目录及已取得正文',{exact:true}).check();
  await page.getByLabel('我有权将选定正文用于本地研究',{exact:true}).check();
  if(await b('保存资料快照').isEnabled())throw new Error('permission change did not clear confirmation');
  await page.getByLabel('确认选定作品和使用范围，保存当前目录及已取得正文',{exact:true}).check();
  await b('保存资料快照').click();await page.getByText(/固定快照已保存|相同内容的固定快照已存在/).waitFor();
  await page.getByText('来源目录尚未证明完整，不能据此声称已取得全书。正文缺失处不补写。',{exact:true}).waitFor();
  await page.getByText('本地研究：允许；远端处理：未允许。',{exact:true}).waitFor();
  checks.push('real downloader local sample import, explicit scope confirmation and honest unknown completeness');
  await page.getByRole('combobox',{name:'资料章节',exact:true}).selectOption({index:1});await b('读取快照正文').click();
  const text=await page.getByRole('textbox',{name:'资料原文',exact:true}).inputValue();
  if(!text.includes('清晨'))throw new Error('fixture original text mismatch');
  const downloaded=page.waitForEvent('download');await b('导出完整资料记录').click();const download=await downloaded;
  if(!download.suggestedFilename().endsWith('.json'))throw new Error('download extension');
  await download.saveAs('output/playwright/research-snapshot.json');
  checks.push('exact snapshot chapter preview and JSON artifact export');
  await b('正文').click();await b('作品资料').click();
  await page.getByRole('button',{name:/纸页之间 · 查看快照/}).first().click();
  await page.getByText('撤回后续研究使用',{exact:true}).click();
  await page.getByLabel('撤回原因',{exact:true}).fill('浏览器验收撤回');await page.getByLabel('确认停用这份快照的后续分析',{exact:true}).check();await b('撤回资料使用').click();
  await page.getByText('已撤回：保留原件供核对，不能用于新分析。',{exact:true}).waitFor();
  checks.push('reload from persisted history and revoke future analysis while retaining original');
  for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('research overflow');await page.screenshot({path:`output/playwright/research-intake-${width}.png`,fullPage:true});}
  checks.push('wide and narrow layout');return {checks};
}

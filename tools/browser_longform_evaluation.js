async(page)=>{
  const b=name=>page.getByRole('button',{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53408');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('资料接入测试').click();await b('长稿验收').click();
  await page.getByLabel('导入长稿验收计划',{exact:true}).setInputFiles('.cache/longform-evaluation-browser/plan.json');
  await page.getByText('受控测试材料：不能作为真实长稿通过证据。',{exact:true}).waitFor();
  await page.getByRole('list',{name:'验收缺项',exact:true}).getByText('至少两部独立授权长稿',{exact:true}).waitFor();
  if(await b('冻结长稿验收计划').isEnabled())throw new Error('freeze enabled before consent');
  await page.getByLabel('确认冻结配置和标注，所选作品不再用于日常研究调参',{exact:true}).check();await b('冻结长稿验收计划').click();
  await page.getByText('验收计划已固定，尚未执行的查询保留在分母中。',{exact:true}).waitFor();
  checks.push('plan import, missing data conditions, controlled evidence label and explicit freeze');
  await page.getByRole('combobox',{name:'验收问题',exact:true}).selectOption({index:1});
  const taskDownload=page.waitForEvent('download');await b('导出不含答案的任务').click();await (await taskDownload).saveAs('output/playwright/longform-evaluation-task.json');
  await page.getByLabel('导入查询核对结果',{exact:true}).setInputFiles('.cache/longform-evaluation-browser/outcome.json');
  await page.getByRole('textbox',{name:'待保存的完整结果',exact:true}).waitFor();
  if(await b('保存查询核对结果').isEnabled())throw new Error('result save enabled before consent');
  await page.getByLabel('确认核对结果和实际用量，不替换已有失败结果',{exact:true}).check();await b('保存查询核对结果').click();
  await page.getByText('固定查询 2 项；完成 1 项。',{exact:true}).waitFor();
  await page.getByText(/费用未知 1 次/).waitFor();
  const reportDownload=page.waitForEvent('download');await b('导出验收报告').click();await (await reportDownload).saveAs('output/playwright/longform-evaluation-report.json');
  checks.push('answer-free task artifact, reviewed result save, missing-query denominator and unknown cost');
  await b('作品资料').click();await page.getByRole('button',{name:/合成作品 · 查看快照/}).click();
  await page.getByText('这部作品已固定用于长稿验收，不能再用于日常研究调参。',{exact:true}).waitFor();
  await b('长稿验收').click();await b('受控长稿流程验收 · 受控测试').click();
  await page.getByText('固定查询 2 项；完成 1 项。',{exact:true}).waitFor();checks.push('source isolation notice and persisted study recovery');
  for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('longform evaluation overflow');await page.screenshot({path:`output/playwright/longform-evaluation-${width}.png`,fullPage:true});}
  checks.push('wide and narrow evaluation layout');return {checks};
}

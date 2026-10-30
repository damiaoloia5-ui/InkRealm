async(page)=>{
  const b=name=>page.getByRole('button',{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53409');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('资料接入测试').click();await b('长稿验收').click();await b('受控长稿流程验收 · 受控测试').click();
  await page.getByText('改稿、生成与全部阶段用量',{exact:true}).click();
  await page.getByLabel('导入阶段核对记录',{exact:true}).setInputFiles('.cache/longform-trials-browser/failed-build.json');
  await page.getByRole('textbox',{name:'待保存的阶段记录',exact:true}).waitFor();
  if(await b('保存阶段核对记录').isEnabled())throw new Error('phase save without confirmation');
  await page.getByLabel('确认保留实际产物、异常和全部失败重试用量',{exact:true}).check();await b('保存阶段核对记录').click();
  await page.getByText(/首建记忆：调用 5 次，已知输入 0 tokens/).waitFor();
  await page.getByText(/全部已登记调用 5 次；输入用量未知 1 次；费用未知 1 次/).waitFor();
  checks.push('failed build retained with unknown input and cost, explicit reviewed save');
  await page.getByLabel('导入阶段核对记录',{exact:true}).setInputFiles('.cache/longform-trials-browser/impact.json');
  await page.getByLabel('确认保留实际产物、异常和全部失败重试用量',{exact:true}).check();await b('保存阶段核对记录').click();
  await page.getByText('全部阶段合计超过固定预算，不能计为预算验收通过。',{exact:true}).waitFor();
  await page.getByText(/改稿影响 · 完成 · /).click();await page.getByText('受影响项召回 50.0%；对照误报 100.0%；另有 0 项未预标。',{exact:true}).waitFor();
  await page.getByText('声明的原稿指纹：不匹配；已观察失效门禁：是。',{exact:true}).waitFor();
  const download=page.waitForEvent('download');await b('导出全部阶段报告').click();await (await download).saveAs('output/playwright/longform-phases.json');
  checks.push('missed impact, false positives, source mismatch and cumulative budget breach remain visible');
  await b('正文').click();await b('长稿验收').click();await b('受控长稿流程验收 · 受控测试').click();await page.getByText('改稿、生成与全部阶段用量',{exact:true}).click();
  await page.getByText('已记录阶段 2/5。',{exact:true}).waitFor();checks.push('persisted phase recovery retains unrecorded stages');
  for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('phase overflow');await page.screenshot({path:`output/playwright/longform-phases-${width}.png`,fullPage:true});}
  checks.push('wide and narrow phase layout');return {checks};
}

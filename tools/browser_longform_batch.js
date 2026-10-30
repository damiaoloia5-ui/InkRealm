async (page) => {
  const b=name=>page.getByRole('button',{name,exact:true});const input=(name,role='textbox')=>page.getByRole(role,{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:49804');
  await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('批次精修').click();await b('多章精修').click();
  await page.getByText('建立精修批次',{exact:true}).click();
  await input('批次名称').fill('浏览器顺序精修 '+Date.now());
  await input('选择来源版本（多选，按显示顺序处理）','listbox').selectOption({index:0});
  await input('批次体裁','combobox').selectOption('essay');await input('批次修改档位','combobox').selectOption('structure');
  await input('目标每块字符数','spinbutton').fill('300');
  await page.getByLabel('确认来源版本、处理顺序和修改范围',{exact:true}).check();
  await input('目标每块字符数','spinbutton').fill('256');
  if(!await b('建立工作分支').isDisabled())throw new Error('stale plan confirmation');
  await page.getByLabel('确认来源版本、处理顺序和修改范围',{exact:true}).check();
  let lost=true;const packets=[];
  await page.route('**/longform-batches',async route=>{
    if(route.request().method()!=='POST')return route.continue();packets.push(route.request().postDataJSON());
    if(lost){lost=false;await route.fetch();await route.abort('failed');}else await route.continue();
  });
  await b('建立工作分支').click();await page.getByRole('alert').waitFor();await b('建立工作分支').click();
  await page.getByText('工作分支已建立，正式稿尚未改变。',{exact:true}).waitFor();await page.unroute('**/longform-batches');
  if(packets.length!==2||JSON.stringify(packets[0])!==JSON.stringify(packets[1]))throw new Error('create retry changed');
  checks.push('fixed sources and lost ACK create retries');
  const selector=input('当前文本块','combobox');const count=await selector.locator('option').count();
  await selector.selectOption({index:1});if(!await b('保存当前块修改').isDisabled())throw new Error('out of order edit enabled');
  await selector.selectOption({index:0});
  await input('修改终点','spinbutton').fill('1');await input('替换文字').fill('丙');await input('修改说明').fill('保留条件，只改叙述称呼');
  if(!await b('正文').isDisabled())throw new Error('unsaved patch navigation enabled');
  await b('保存当前块修改').click();await page.getByText('修改已保存到工作分支；当前块及相关后块需重新回读。',{exact:true}).waitFor();
  if(!await b('接受完整批次').isDisabled())throw new Error('partial branch accept enabled');
  const review=async()=>{
    for(const label of ['已核对原意与事实限定','已核对与前文的接缝','已核对整稿约束和后文条件'])await page.getByLabel(label,{exact:true}).check();
    await input('本块回读说明').fill('合成作者回读，确认当前块与前文连接。');await b('记录当前块回读').click();
    await page.getByText('当前块回读已记录，可以继续下一块。',{exact:true}).waitFor();
  };
  await review();await selector.selectOption({index:1});await review();
  await selector.selectOption({index:0});await page.getByText('移动整个文本块',{exact:true}).click();
  await input('结构移动说明').fill('把开场段放到本文末尾，随后重新核对接缝。');await b('保存结构移动').click();
  await page.getByText('移动已保存，受影响接缝与后块需重新回读。',{exact:true}).waitFor();
  await page.getByText(new RegExp('已回读 0 / '+count+' 块')).waitFor();
  const partialDownload=page.waitForEvent('download');await b('导出工作稿与覆盖报告').click();await (await partialDownload).saveAs('output/playwright/longform-partial.json');
  await b('刷新批次进度').click();await page.getByText(new RegExp('已回读 0 / '+count+' 块')).waitFor();
  checks.push('sequential edit, unsaved protection, structural movement and honest partial export/recovery');
  for(let i=0;i<count;i++){await selector.selectOption({index:i});await review();}
  await input('整体回读说明').fill('合成全批次回读。');
  await page.getByLabel('确认已回读完整批次与全部接缝，接受所列版本',{exact:true}).check();
  await input('整体回读说明').fill('合成全批次回读，核对首尾与条件。');
  if(!await b('接受完整批次').isDisabled())throw new Error('stale overall confirmation');
  await page.getByLabel('确认已回读完整批次与全部接缝，接受所列版本',{exact:true}).check();
  let acceptLost=true;const acceptancePackets=[];
  await page.route('**/longform-batches/*/accept',async route=>{
    acceptancePackets.push(route.request().postDataJSON());
    if(acceptLost){acceptLost=false;await route.fetch();await route.abort('failed');}else await route.continue();
  });
  await b('接受完整批次').click();await page.getByRole('alert').waitFor();await b('接受完整批次').click();
  await page.getByText('本批次已经整体接受，历史版本保留。',{exact:true}).waitFor();await page.unroute('**/longform-batches/*/accept');
  if(acceptancePackets.length!==2||JSON.stringify(acceptancePackets[0])!==JSON.stringify(acceptancePackets[1]))throw new Error('accept retry changed');
  const completeDownload=page.waitForEvent('download');await b('导出工作稿与覆盖报告').click();await (await completeDownload).saveAs('output/playwright/longform-accepted.json');
  checks.push('whole-batch review and idempotent acceptance with complete export');
  for(const width of [1440,720]){
    await page.setViewportSize({width,height:1000});
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('batch panel overflow');
    await page.getByRole('region',{name:'多章精修',exact:true}).screenshot({path:`output/playwright/longform-batch-${width}.png`});
  }
  checks.push('wide and narrow working-branch layout');return {checks,count};
}

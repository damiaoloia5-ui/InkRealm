async (page) => {
  const b=name=>page.getByRole('button',{name,exact:true});
  const checks=[];
  await b('评估作品').click();await b('对照评估').click();
  const panel=page.getByRole('region',{name:'对照评估'});
  await page.getByText('建立对照计划',{exact:true}).click();
  await page.getByLabel('已授权的写作配置').selectOption({index:1});
  const development=await page.getByLabel('开发样本').locator('option').filter({hasText:'development'}).first().getAttribute('value');
  const holdout=await page.getByLabel('独立留出样本').locator('option').filter({hasText:'holdout'}).first().getAttribute('value');
  await page.getByLabel('开发样本').selectOption(development);
  await page.getByLabel('独立留出样本').selectOption(holdout);
  await page.getByLabel('确认固定样本与评价门槛').check();
  await page.getByRole('textbox',{name:'评估名称',exact:true}).fill('合成界面评估 '+Date.now());
  if(!await b('保存对照计划').isDisabled())throw new Error('confirmation survives changed study');
  await page.getByLabel('确认固定样本与评价门槛').check();
  let lost=true;const packets=[];
  await page.route('**/evaluations',async route=>{
    if(route.request().method()!=='POST')return route.continue();
    packets.push(route.request().postDataJSON());
    if(lost){lost=false;await route.fetch();await route.abort('failed');}else await route.continue();
  });
  await b('保存对照计划').click();await panel.getByRole('alert').waitFor();
  await b('保存对照计划').click();await panel.getByText(/当前结论：证据不足/).waitFor();
  await page.unroute('**/evaluations');
  if(packets.length!==2||JSON.stringify(packets[0])!==JSON.stringify(packets[1]))throw new Error('study retry changed payload');
  checks.push('fixed plan confirmation and lost ACK retry');
  await page.getByLabel('记录哪个样本').selectOption({index:1});
  await page.getByRole('textbox',{name:'结果说明',exact:true}).fill('合成失败保留');
  await page.getByLabel('确认保留本次结果').check();await b('保存尝试记录').click();
  await panel.getByText(/开发：计划 1 次，待记录 0，失败 1/).waitFor();
  await page.getByLabel('记录哪个样本').selectOption({index:2});
  await page.getByRole('combobox',{name:'尝试结果',exact:true}).selectOption('completed');
  await page.getByLabel('候选版本').selectOption({index:1});
  await page.getByLabel('实际费用（分，未知留空）').fill('12');
  await page.getByRole('textbox',{name:'结果说明',exact:true}).fill('合成完成记录');
  await page.getByLabel('确认保留本次结果').check();await b('保存尝试记录').click();
  await b('匿名阅读').waitFor();await b('匿名阅读').click();
  await page.getByRole('heading',{name:'文本 A',exact:true}).waitFor();
  if(await page.getByLabel('查看评估').count())throw new Error('administrative view leaked into reading');
  await page.getByRole('combobox',{name:'阅读选择',exact:true}).selectOption('neither');
  await page.getByRole('textbox',{name:'具体理由',exact:true}).fill('合成读者认为两者都不好');
  await page.getByLabel('确认实际阅读并保存评价').check();
  await b('保存阅读评价').click();await panel.getByText(/当前结论：未达到门槛/).waitFor();
  await panel.getByText(/已知费用 12 分；费用未知 1 次/).waitFor();
  checks.push('failure and unknown fees retained, blind pair permits neither');
  await b('刷新评估结果').click();await panel.getByText(/当前结论：未达到门槛/).waitFor();
  for(const width of [1440,720]){
    await page.setViewportSize({width,height:1000});
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('evaluation overflow '+width);
    await panel.screenshot({path:`output/playwright/evaluation-${width}.png`});
  }
  checks.push('persisted report and responsive layout');
  return {passed:checks,real_readers:false,real_model:false};
}

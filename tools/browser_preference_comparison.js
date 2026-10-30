async (page) => {
  const b=name=>page.getByRole('button',{name,exact:true});const checks=[];
  await b('空作品').click();await b('场景生成').click();
  const panel=page.getByRole('region',{name:'作者偏好对照'});
  await page.getByRole('combobox',{name:'查看偏好对照',exact:true}).selectOption({label:'合成待取消条件'});
  await b('取消未生成条件：启用作者偏好').click();await b('取消未生成条件：启用作者偏好').waitFor({state:'hidden'});
  await b('取消未生成条件：不加入作者偏好').click();await b('取消未生成条件：不加入作者偏好').waitFor({state:'hidden'});
  if(await b('匿名阅读两种偏好条件').count())throw new Error('cancelled arms become readable');
  await panel.getByText('未派发取消 · 实际输入用量：0',{exact:true}).first().waitFor();
  checks.push('unused conditions retained as cancelled, no fabricated reading pair');
  await page.getByRole('combobox',{name:'查看偏好对照',exact:true}).selectOption({label:'合成偏好对照'});
  await b('匿名阅读两种偏好条件').click();await page.getByRole('heading',{name:'匿名阅读偏好对照',exact:true}).waitFor();
  if(await b('准备本次运行').isVisible())throw new Error('generation controls leak into blind reading');
  if(await page.getByRole('combobox',{name:'查看偏好对照',exact:true}).count())throw new Error('condition metadata visible in reading');
  await page.getByRole('combobox',{name:'偏好对照阅读选择',exact:true}).selectOption('tie');
  await page.getByRole('textbox',{name:'偏好对照具体理由',exact:true}).fill('合成阅读，两种条件无明显差别。');
  await page.getByLabel('发现偏好误用').check();
  await page.getByRole('spinbutton',{name:'文本 A 作者修改用时（秒）',exact:true}).fill('12');
  await page.getByRole('spinbutton',{name:'文本 B 作者修改用时（秒）',exact:true}).fill('18');
  await page.getByLabel('确认已阅读两份文本并记录实际用时').check();
  await page.getByRole('textbox',{name:'偏好对照评审人',exact:true}).fill('合成评审者');
  if(!await b('保存偏好对照评价').isDisabled())throw new Error('stale reading confirmation');
  await page.getByLabel('确认已阅读两份文本并记录实际用时').check();
  let lost=true;const packets=[];
  await page.route('**/preference-comparisons/*/review',async route=>{
    packets.push(route.request().postDataJSON());
    if(lost){lost=false;await route.fetch();await route.abort('failed');}else await route.continue();
  });
  await b('保存偏好对照评价').click();await panel.getByRole('alert').waitFor();
  await b('保存偏好对照评价').click();await panel.getByText(/阅读结论：无明显差别/).waitFor();
  await page.unroute('**/preference-comparisons/*/review');
  if(packets.length!==2||JSON.stringify(packets[0])!==JSON.stringify(packets[1]))throw new Error('reading retry changed');
  await panel.getByText(/偏好误用：有.*A 12 秒，B 18 秒/).waitFor();
  checks.push('blind reading, misapplication/edit time, fresh confirmation and lost ACK');
  await b('刷新偏好对照').click();await panel.getByText(/阅读结论：无明显差别/).waitFor();
  for(const width of [1440,720]){
    await page.setViewportSize({width,height:1000});
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('preference comparison overflow');
    await panel.screenshot({path:`output/playwright/preference-comparison-${width}.png`});
  }
  checks.push('persisted review and wide/narrow layout');return {checks};
}

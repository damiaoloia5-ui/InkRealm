async (page) => {
  const b=name=>page.getByRole('button',{name,exact:true});const checks=[];
  await b('评估作品').click();await b('对照评估').click();
  await page.getByRole('combobox',{name:'查看评估',exact:true}).selectOption({index:1});
  await page.getByText('关联原稿与候选的检测对照',{exact:true}).click();
  await page.getByText(/已记录 2 \/ 最多 2 次；完成 1，失败 1/).waitFor();
  await page.getByText(/已知费用 10 分（CNY）；费用未知 1 次/).waitFor();
  await page.getByText(/AI 指标：0 %.*历史或候选版本/).waitFor();
  await page.getByText(/AI 指标：12 %.*历史或候选版本/).waitFor();
  await page.getByText(/当前结论：证据不足/).waitFor();
  checks.push('all attempts, unknown fees, version-specific raw values and separate reading conclusion');
  await page.getByRole('combobox',{name:'检测对照对应候选',exact:true}).selectOption({index:1});
  await page.getByRole('combobox',{name:'原稿检测计划',exact:true}).selectOption({index:1});
  await page.getByRole('combobox',{name:'候选检测计划',exact:true}).selectOption({index:1});
  await page.getByRole('textbox',{name:'检测配对说明',exact:true}).fill('合成界面事前配对');
  await page.getByLabel('确认在两侧检测开始前固定配对').check();
  await page.getByRole('textbox',{name:'检测配对说明',exact:true}).fill('合成界面事前配对，保留全部尝试');
  if(!await b('固定检测对照').isDisabled())throw new Error('stale pair confirmation');
  await page.getByLabel('确认在两侧检测开始前固定配对').check();
  let lost=true;const packets=[];
  await page.route('**/detection-pairs',async route=>{
    if(route.request().method()!=='POST')return route.continue();
    packets.push(route.request().postDataJSON());
    if(lost){lost=false;await route.fetch();await route.abort('failed');}else await route.continue();
  });
  await b('固定检测对照').click();await page.getByRole('alert').waitFor();
  await b('固定检测对照').click();await page.getByRole('heading',{name:'fixture · future-service',exact:true}).waitFor();
  await page.unroute('**/detection-pairs');
  if(packets.length!==2||JSON.stringify(packets[0])!==JSON.stringify(packets[1]))throw new Error('pair retry changed');
  if(await page.getByRole('heading',{name:'fixture · future-service',exact:true}).count()!==1)throw new Error('duplicate pair');
  checks.push('fixed plan confirmation and lost ACK retry without duplicate pairing');
  await b('刷新检测配对与结果').click();
  await page.getByRole('heading',{name:'fixture · future-service',exact:true}).waitFor();
  for(const width of [1440,720]){
    await page.setViewportSize({width,height:1000});
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('detection pair overflow');
    await page.getByRole('region',{name:'对照评估'}).screenshot({path:`output/playwright/evaluation-detection-${width}.png`});
  }
  checks.push('persisted pairs and wide/narrow layout');return {checks};
}

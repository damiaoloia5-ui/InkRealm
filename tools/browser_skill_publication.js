async (page) => {
  const b=name=>page.getByRole('button',{name,exact:true});
  const checks=[];
  await b('精修夹具').click();await b('对照评估').click();
  await page.getByRole('combobox',{name:'查看评估',exact:true}).selectOption({index:1});
  await page.getByText('默认配置发布与撤回',{exact:true}).click();
  await page.getByText('本地证据满足发布校验，仍须作者确认。',{exact:true}).waitFor();
  await page.getByRole('combobox',{name:'发布决定',exact:true}).selectOption('publish_default');
  await page.getByRole('textbox',{name:'发布或撤回说明',exact:true}).fill('合成浏览器发布，只验证程序');
  await page.getByLabel('确认复核证据与上述范围').check();
  await page.getByRole('textbox',{name:'发布复核人',exact:true}).fill('合成评审人');
  if(!await b('保存发布决定').isDisabled())throw new Error('confirmation survives changed actor');
  await page.getByLabel('确认复核证据与上述范围').check();
  const packets=[];let lost=true;
  await page.route('**/publication',async route=>{
    if(route.request().method()!=='POST')return route.continue();
    packets.push(route.request().postDataJSON());
    if(lost){lost=false;await route.fetch();await route.abort('failed');}else await route.continue();
  });
  await b('保存发布决定').click();await page.getByRole('alert').waitFor();
  await b('保存发布决定').click();await b('撤回这份默认发布').waitFor();
  await page.unroute('**/publication');
  if(packets.length!==2||JSON.stringify(packets[0])!==JSON.stringify(packets[1]))throw new Error('publication retry differs');
  if(await b('撤回这份默认发布').count()!==1)throw new Error('duplicate publication');
  checks.push('scope, fresh confirmation, lost ACK idempotency');
  await b('文章精修').click();
  await page.getByRole('combobox',{name:'选择已有文章或已接受章节',exact:true}).selectOption({label:'原件 · 独立文章'});
  await page.getByText('恢复精修记录',{exact:true}).click();
  await page.getByRole('button',{name:/^article-review · completed/}).first().click();
  await page.getByRole('combobox',{name:'默认发布',exact:true}).selectOption({index:1});
  await b('授权此默认配置，最多 6 次调用').click();
  await page.getByText('已授权限定范围的默认配置，尚未派发。',{exact:true}).waitFor();
  await page.locator('.studio-issue input').first().check();
  await b('准备当前步骤').click();
  await page.getByText('运行已准备，尚未派发。',{exact:true}).waitFor();
  checks.push('published default selected and prepared in refinement without dispatch');
  await b('对照评估').click();
  await page.getByRole('combobox',{name:'查看评估',exact:true}).selectOption({index:1});
  await page.getByText('默认配置发布与撤回',{exact:true}).click();
  await page.getByRole('textbox',{name:'发布或撤回说明',exact:true}).fill('合成撤回，旧稿仍保留');
  await page.getByLabel('确认复核证据与上述范围').check();
  await b('撤回这份默认发布').click();
  await b('撤回这份默认发布').waitFor({state:'hidden'});
  await page.getByText(/默认发布已失效或撤回/).first().waitFor();
  if(await b('撤回这份默认发布').count())throw new Error('withdrawal not reflected');
  checks.push('withdrawal persisted without deleting evaluation');
  for(const width of [1440,720]) {
    await page.setViewportSize({width,height:1000});
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('publication overflow');
    await page.screenshot({path:`output/playwright/publication-${width}.png`,fullPage:true});
  }
  checks.push('wide/narrow layout');return {checks};
}

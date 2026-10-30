async (page) => {
  const b=name=>page.getByRole('button',{name,exact:true});
  await b('精修夹具').click();
  await b('文章精修').click();
  await page.getByRole('combobox',{name:'选择已有文章或已接受章节',exact:true}).selectOption({label:'原件 · 独立文章'});
  await page.getByRole('combobox',{name:'生成所属评估',exact:true}).selectOption({label:'预登记诊断'});
  await page.getByRole('combobox',{name:'预定生成尝试',exact:true}).selectOption({index:1});
  await b('采用评估固定配置').click();
  await page.getByText('本次生成将先登记到评估，再派发模型。尚未开始调用。',{exact:true}).waitFor();
  if (!await page.getByRole('combobox',{name:'模型',exact:true}).isDisabled())throw new Error('fixed model editable');
  if (await page.getByRole('combobox',{name:'模型',exact:true}).inputValue() !== 'fixture-model')throw new Error('fixed model not displayed');
  if (!await b('建立精修实验授权').isDisabled())throw new Error('fixed profile replaceable');
  await page.getByRole('combobox',{name:'体裁',exact:true}).selectOption('commentary');
  if(await page.getByRole('status').filter({hasText:'本次生成将先登记'}).count())throw new Error('binding survives genre change');
  await page.getByRole('combobox',{name:'生成所属评估',exact:true}).selectOption({label:'预登记诊断'});
  await page.getByRole('combobox',{name:'预定生成尝试',exact:true}).selectOption({index:1});
  await b('采用评估固定配置').click();
  await b('固定来源与精修范围').click();
  await page.getByText('精修任务已固定。改范围时请重新建立任务。',{exact:true}).waitFor();
  if(await page.getByRole('status').filter({hasText:'本次生成将先登记'}).count())throw new Error('binding survives new job');
  await page.getByRole('combobox',{name:'预定生成尝试',exact:true}).selectOption({index:1});
  await b('采用评估固定配置').click();
  await b('准备当前步骤').click();
  await page.getByText('运行已准备，尚未派发。',{exact:true}).waitFor();
  if(await b('确认开始精修调用').isDisabled())throw new Error('fixed profile not wired');
  for(const width of [1440,720]) {
    await page.setViewportSize({width,height:1000});
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('binding overflow');
    await page.screenshot({path:`output/playwright/evaluation-binding-${width}.png`,fullPage:true});
  }
  return {checks:['fixed model/profile and matching source','binding invalidation on genre/job changes','real prepare without model dispatch','wide and narrow layout']};
}

async (page) => {
  const button=name=>page.getByRole('button',{name,exact:true});const checks=[];
  await button('开发配对').click();
  await page.getByLabel('回环地址').fill('http://127.0.0.1:49803');
  await page.getByLabel('临时会话').fill('fixture-session-browser-only');
  await button('连接').click();await page.getByText('本地引擎已连接',{exact:true}).waitFor();
  await button('灵感与规划').click();await button('长篇规划验收').click();
  await page.getByRole('heading',{name:'多卷与支线',exact:true}).waitFor();
  if(await page.locator('.chapter-sheet').count()!==20)throw new Error('chapter pagination missing');
  await page.getByRole('spinbutton',{name:'章纲页码（每页二十章）',exact:true}).fill('2');
  if(await page.locator('.chapter-sheet').count()!==8)throw new Error('second page wrong');
  await page.getByRole('combobox',{name:'按卷或事件弧筛选',exact:true}).selectOption('volume-b');
  if(await page.locator('.chapter-sheet').count()!==2)throw new Error('volume navigation wrong');
  if(await page.getByRole('spinbutton',{name:'章位',exact:true}).first().inputValue()!=='501')throw new Error('distant outline missing');
  checks.push('twenty-chapter pagination and distant volume navigation');
  await page.getByRole('combobox',{name:'按卷或事件弧筛选',exact:true}).selectOption('');
  await page.getByRole('textbox',{name:'这一章发生的变化',exact:true}).first().fill('甲把原信藏在门后，留下日后追查的铺垫。');
  await button('保存为候选').click();
  await page.getByText('候选已保存；选用后才会成为当前规划。',{exact:true}).waitFor();
  await button('检查规划影响').click();
  const impact=page.getByRole('region',{name:'规划影响预览',exact:true});
  await impact.getByText('依赖影响 · 2',{exact:true}).waitFor();
  await impact.getByText('第 501 章 · 旧信重现',{exact:true}).waitFor();
  await impact.getByText('第 502 章 · 追查旧信',{exact:true}).waitFor();
  if((await impact.textContent()).includes('无关的支线'))throw new Error('unrelated chapter affected');
  checks.push('saved-version impact traces setup and downstream dependency without unrelated chapter');
  await button('添加卷总纲').click();
  await page.getByRole('textbox',{name:'卷名',exact:true}).last().fill('未写的远方');
  await page.getByRole('textbox',{name:'卷总纲',exact:true}).last().fill('只确定远期冲突，细纲留待后续补充。');
  if(!await button('检查规划影响').isDisabled())throw new Error('dirty impact is actionable');
  let lost=true;const packets=[];
  await page.route('**/workspace/projects/*/branches/*/plans',async route=>{
    if(route.request().method()!=='POST')return route.continue();
    packets.push(route.request().postDataJSON());
    if(lost){lost=false;await route.fetch();await route.abort('failed');}else await route.continue();
  });
  await button('保存为候选').click();await page.getByRole('alert').waitFor();
  await button('保存为候选').click();
  await page.getByText('候选已保存；选用后才会成为当前规划。',{exact:true}).waitFor();
  await page.unroute('**/workspace/projects/*/branches/*/plans');
  if(packets.length!==2||JSON.stringify(packets[0])!==JSON.stringify(packets[1]))throw new Error('retry identity changed');
  await button('连读').click();
  const prose=await page.locator('.planning-reading pre').textContent();
  for(const text of ['未写的远方','拟在第 501 章触发','未来身份揭示'])if(!prose.includes(text))throw new Error('readable longform missing '+text);
  await button('结构').click();
  await page.locator('.planning-history button').filter({hasText:'版本 1'}).click();
  await page.getByText('正在查看已保存版本；修改会另存新候选。',{exact:true}).waitFor();
  if(await page.getByRole('textbox',{name:'卷名',exact:true}).count()!==2)throw new Error('original mutated');
  checks.push('future volume editing, lost ACK retry, readable triggers and immutable original');
  for(const width of [1440,720]){
    await page.setViewportSize({width,height:1000});
    await page.getByRole('region',{name:'多卷与支线规划',exact:true}).scrollIntoViewIfNeeded();
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('longform overflow');
    await page.getByRole('region',{name:'多卷与支线规划',exact:true}).screenshot({path:`output/playwright/planning-longform-${width}.png`});
  }
  checks.push('wide and narrow editable layout');return {checks};
}


async(page)=>{
  const b=name=>page.getByRole('button',{name,exact:true});const input=(name,role='textbox')=>page.getByRole(role,{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:49807');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('撤回夹具').click();await b('故事记忆').click();
  await page.getByText('查看旧章或设定的影响范围',{exact:true}).click();
  await input('搜索记忆名称或标识').fill('持有');await b('搜索影响起点').click();
  await page.getByLabel('事实/主张 · 持有：铜符',{exact:true}).check();await b('分析已登记依赖').click();
  await page.getByText('直接关联 1 项，后续依赖 2 项，未进入已登记依赖链 1 项。',{exact:true}).waitFor();
  const knowledge=page.getByText('后续依赖 · 人物认知 · 已知',{exact:true});
  await knowledge.click();await knowledge.locator('..').getByText(/来源版本 .*，原文位置 0–1/).waitFor();
  checks.push('record search, transitive event/knowledge impact and source evidence');
  await b('移除起点：持有：铜符').click();await page.getByText('起点或当前版本已变化，以下为旧清单，请重新分析。',{exact:true}).waitFor();
  await input('影响起点','combobox').selectOption('source');await input('影响来源章节','combobox').selectOption({label:'1 · 铜符'});
  await input('影响来源版本','combobox').selectOption({index:1});await input('影响范围终点','spinbutton').fill('1');await b('分析已登记依赖').click();
  await page.getByText('直接关联 3 项，后续依赖 0 项，未进入已登记依赖链 1 项。',{exact:true}).waitFor();
  await input('按影响章节查看','combobox').selectOption({index:1});
  checks.push('changed scope invalidates old preview, exact chapter/version range and chapter filter');
  await input('影响范围起点','spinbutton').fill('2');await input('影响范围终点','spinbutton').fill('4');await b('分析已登记依赖').click();
  await page.getByText('直接关联 0 项，后续依赖 0 项，未进入已登记依赖链 4 项。',{exact:true}).waitFor();
  await page.getByText('未命中不等于不受影响；此清单不会缩小正式记忆重建或清除过期状态。',{exact:true}).waitFor();
  checks.push('unmatched source range is not presented as semantic safety');
  await input('影响范围起点','spinbutton').fill('0');await input('影响范围终点','spinbutton').fill('1');await b('分析已登记依赖').click();
  for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('impact overflow');await page.getByText('查看旧章或设定的影响范围',{exact:true}).locator('..').screenshot({path:`output/playwright/memory-impact-${width}.png`});}
  checks.push('wide/narrow impact layout');return {checks};
}

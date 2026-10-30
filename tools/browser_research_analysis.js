async(page)=>{
 const b=name=>page.getByRole('button',{name,exact:true});const input=(name,role='textbox')=>page.getByRole(role,{name,exact:true});const checks=[];
 await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53415');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();await page.getByText('本地引擎已连接',{exact:true}).waitFor();
 await b('正式创作室').click();await b('资料接入测试').click();await b('作品资料').click();await page.getByText('定期模型分析（默认关闭）',{exact:true}).click();
 if(await page.getByLabel('启用收集后的模型分析',{exact:true}).isChecked())throw new Error('analysis enabled by default');
 await b('绑定当前账户并刷新授权').click();await page.getByText('已选当前账户，保存前请重新确认。',{exact:true}).waitFor();
 await input('定期分析模型','combobox').selectOption('fixture-model');await input('定期分析实验授权','combobox').selectOption({index:1});await input('自动分析用量策略','combobox').selectOption('subscription');
 await page.getByLabel('启用收集后的模型分析',{exact:true}).check();await page.getByLabel('允许按所选用量策略无人值守调用，订阅模式可能消耗 credits',{exact:true}).check();
 await page.getByLabel('确认固定账户、选段范围和自动分析预算',{exact:true}).check();await input('每章开头选取字符数','spinbutton').fill('1000');if(await b('保存定期分析计划').isEnabled())throw new Error('edited limits retained confirmation');
 await page.getByLabel('确认固定账户、选段范围和自动分析预算',{exact:true}).check();await b('保存定期分析计划').click();await page.getByText('定期分析计划已保存。',{exact:true}).waitFor();checks.push('explicit account, usage and range consent with edit invalidation');
 await b('检查最近一轮分析').click();await page.getByText(/待作者回读 · 结果待作者回读接受/).waitFor();await page.getByText(/选取 2\/2 章开头片段/).waitFor();await b('检查最近一轮分析').click();if(await page.getByText(/研究调用：/).count()!==1)throw new Error('duplicate automatic analysis');checks.push('collected excerpts analyzed once and retained for author acceptance');
 await page.getByLabel('启用收集后的模型分析',{exact:true}).uncheck();await page.getByLabel('确认固定账户、选段范围和自动分析预算',{exact:true}).check();await b('保存定期分析计划').click();await page.getByText('定期分析计划已保存。',{exact:true}).waitFor();await b('刷新分析记录').click();
 await b('正文').click();await b('作品资料').click();await page.getByText('定期模型分析（默认关闭）',{exact:true}).click();if(await page.getByLabel('启用收集后的模型分析',{exact:true}).isChecked())throw new Error('disabled state did not persist');await page.getByText(/待作者回读 · 结果待作者回读接受/).waitFor();checks.push('disable survives reopening while outcome remains');
 for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('analysis overflow');await page.screenshot({path:`output/playwright/research-analysis-${width}.png`,fullPage:true});}checks.push('wide and narrow layout');return {checks};
}

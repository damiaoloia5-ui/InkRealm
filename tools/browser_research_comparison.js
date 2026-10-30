async(page)=>{
 const b=name=>page.getByRole('button',{name,exact:true});const input=(name,role='textbox')=>page.getByRole(role,{name,exact:true});const checks=[];
 await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53414');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
 await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('资料接入测试').click();await b('01 合成首章').click();await b('场景生成').click();
 await input('模型','combobox').selectOption('fixture-model');await page.getByLabel('允许本作品在上述上限内使用所选模型进行声音、初稿、诊断和局部修订实验').check();await b('建立本作品实验授权').click();
 await page.getByText('实验已授权。准备不会派发，点击开始才调用模型。',{exact:true}).waitFor();await input('本场的动作、对话意图与心理转折').fill('用合成场景验证案例对照流程');
 await page.getByText('为本场选择研究案例（可选）',{exact:true}).click();await page.getByRole('button',{name:/选择案例版本 .*可用/}).click();await page.getByLabel('引用方法 case-a',{exact:true}).check();await input('选择这些案例的场景理由').fill('仅核对方法引用，不证明效果');
 await b('准备本次运行').click();await page.getByText('依据已固定，尚未派发。',{exact:true}).waitFor();await input('对照内容','combobox').selectOption('research');
 await page.getByText('固定新的案例对照',{exact:true}).click();await input('案例对照名称').fill('合成案例对照');
 if(await b('固定案例对照计划').isEnabled())throw new Error('missing plan consent');await page.getByLabel('确认固定两次条件及分别计入调用预算').check();await b('固定案例对照计划').click();
 await b('生成：启用研究案例').click();await b('保存实际结果：启用研究案例').click();
 await b('生成：不加入研究案例').click();await b('保存实际结果：不加入研究案例').click();
 await b('匿名阅读两种案例条件').click();await page.getByRole('heading',{name:'匿名阅读案例对照',exact:true}).waitFor();
 if(await b('准备本次运行').isVisible()||await input('对照内容','combobox').count())throw new Error('condition controls visible during blind reading');checks.push('frozen two-arm local generation and anonymous paired reading');
 await input('案例对照阅读选择','combobox').selectOption('tie');await input('案例对照具体理由').fill('合成测试只验证流程，两份没有明显差别');await page.getByLabel('发现案例误用').check();await input('文本 A 作者修改用时（秒）','spinbutton').fill('12');await input('文本 B 作者修改用时（秒）','spinbutton').fill('20');
 await page.getByLabel('确认已阅读两份文本并记录实际用时').check();await input('案例对照评审人').fill('合成评审');if(await b('保存案例对照评价').isEnabled())throw new Error('review edit did not clear confirmation');await page.getByLabel('确认已阅读两份文本并记录实际用时').check();
 await b('保存案例对照评价').click();await page.getByText(/阅读结论：无明显差别/).waitFor();await page.getByText(/案例误用：有/).waitFor();await b('刷新案例对照').click();checks.push('misapplication, edit time, renewed confirmation and persisted conclusion');
 await input('对照内容','combobox').selectOption('preferences');if(await input('查看偏好对照','combobox').locator('option').count()!==1)throw new Error('research records leaked into preference studies');await input('对照内容','combobox').selectOption('research');await input('查看案例对照','combobox').selectOption({label:'合成案例对照'});await page.getByText(/案例误用：有/).waitFor();checks.push('research and preference studies stay independent');
 for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('research comparison overflow');await page.getByRole('region',{name:'研究案例对照'}).screenshot({path:`output/playwright/research-comparison-${width}.png`});}checks.push('wide and narrow layout');return {checks};
}

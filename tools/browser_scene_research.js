async(page)=>{
  const b=name=>page.getByRole('button',{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53413');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('资料接入测试').click();await b('01 合成首章').click();await b('场景生成').click();
  await page.getByRole('combobox',{name:'模型',exact:true}).selectOption('fixture-model');
  await page.getByLabel('允许本作品在上述上限内使用所选模型进行声音、初稿、诊断和局部修订实验').check();await b('建立本作品实验授权').click();
  await page.getByText('实验已授权。准备不会派发，点击开始才调用模型。',{exact:true}).waitFor();
  await page.getByLabel('本场的动作、对话意图与心理转折',{exact:true}).fill('通过动作试探对方的真实意图');
  await page.getByText('为本场选择研究案例（可选）',{exact:true}).click();await page.getByRole('button',{name:/选择案例版本 .*可用/}).click();
  if(await b('准备本次运行').isEnabled())throw new Error('empty selection should block preparation');
  await page.getByLabel('引用方法 case-a',{exact:true}).check();await page.getByRole('textbox',{name:'选择这些案例的场景理由',exact:true}).fill('借鉴动作的作用，按本书人物重新组织');
  await page.getByRole('combobox',{name:'阶段',exact:true}).selectOption('review');await page.getByRole('combobox',{name:'阶段',exact:true}).selectOption('draft');
  await page.getByText('为本场选择研究案例（可选）',{exact:true}).click();
  await page.getByLabel('引用方法 case-a',{exact:true}).waitFor();if(!await page.getByLabel('引用方法 case-a',{exact:true}).isChecked())throw new Error('selection lost on stage switch');
  await b('准备本次运行').click();await page.getByText('依据已固定，尚未派发。',{exact:true}).waitFor();
  if(!await page.getByRole('textbox',{name:'选择这些案例的场景理由',exact:true}).isVisible())await page.getByText('为本场选择研究案例（可选）',{exact:true}).click();
  await page.getByRole('textbox',{name:'选择这些案例的场景理由',exact:true}).fill('借鉴动作的作用，保留反例边界');
  if(await b('确认开始 · 使用所选账户额度').count())throw new Error('edited reason retained prepared scope');
  checks.push('explicit choice, reason and stage restoration; edits invalidate preparation');
  const preparedResponse=page.waitForResponse(r=>r.url().endsWith('/runs/prepare')&&r.ok());await b('准备本次运行').click();const prepared=await(await preparedResponse).json();
  const research=prepared.scope.skill_context.inputs.context_material.external_research;
  if(research.cases.length!==1||research.kind!=='external_observations_not_story_facts'||research.selection_reason!=='借鉴动作的作用，保留反例边界')throw new Error('incorrect prepared research');
  await b('确认开始 · 使用所选账户额度').click();await page.getByRole('heading',{name:'候选正文',exact:true}).waitFor();
  if(!await b('保存到本章候选').isEnabled())throw new Error('completed candidate unavailable');
  checks.push('bounded external cases reach real local execution pipeline and checked draft');
  await b('本场不使用研究案例').click();const plainResponse=page.waitForResponse(r=>r.url().endsWith('/runs/prepare')&&r.ok());await b('准备本次运行').click();const plain=await(await plainResponse).json();
  if(plain.scope.skill_context.inputs.context_material.external_research)throw new Error('cleared cases remained in prompt');checks.push('explicit no-research path removes reference from request');
  for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('scene research overflow');await page.screenshot({path:`output/playwright/scene-research-${width}.png`,fullPage:true});}
  checks.push('wide and narrow layout');return {checks};
}

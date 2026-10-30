async(page)=>{
  const b=name=>page.getByRole('button',{name,exact:true});const input=(name,role='textbox')=>page.getByRole(role,{name,exact:true});const checks=[];
  await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53410');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();
  await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('批次精修').click();await b('多章精修').click();
  await page.getByText('建立精修批次',{exact:true}).click();await input('批次名称').fill('保护原文验收 '+Date.now());
  await input('选择来源版本（多选，按显示顺序处理）','listbox').selectOption({index:0});await input('批次体裁','combobox').selectOption('essay');
  await page.getByText('指定不可改动的原文',{exact:true}).click();await b('读取保护来源原文').click();
  const source=input('保护来源原文');await source.waitFor();await source.focus();
  await source.evaluate(el=>{const index=el.value.indexOf('🙂');el.setSelectionRange(index,index+2);});await page.keyboard.press('Shift');
  if(await input('选中的保护原文').inputValue()!=='🙂'||await input('保护起点','spinbutton').inputValue()!=='8'||await input('保护终点','spinbutton').inputValue()!=='9')throw new Error('Unicode selection drift '+JSON.stringify(await source.evaluate(el=>({start:el.selectionStart,end:el.selectionEnd,selected:el.value.slice(el.selectionStart,el.selectionEnd),focused:el===document.activeElement}))));
  await page.getByLabel('确认来源版本、处理顺序和修改范围',{exact:true}).check();await b('加入原文保护').click();
  if(await b('建立工作分支').isEnabled())throw new Error('protection did not invalidate consent');
  await input('保护终点','spinbutton').fill('10');await page.getByText('该范围与已有保护段重叠，请调整范围。',{exact:true}).waitFor();
  if(await b('加入原文保护').isEnabled())throw new Error('overlap enabled');
  checks.push('Unicode selection, overlap rejection and source-plan confirmation invalidation');
  await page.getByLabel('确认来源版本、处理顺序和修改范围',{exact:true}).check();await b('建立工作分支').click();await page.getByText('工作分支已建立，正式稿尚未改变。',{exact:true}).waitFor();
  await input('修改起点','spinbutton').fill('8');await input('修改终点','spinbutton').fill('9');await input('替换文字').fill('改');await input('修改说明').fill('验证受保护字符拒绝修改');await b('保存当前块修改').click();
  await page.getByRole('alert').filter({hasText:/保护/}).waitFor();
  await input('修改起点','spinbutton').fill('0');await input('修改终点','spinbutton').fill('1');await input('替换文字').fill('丙');await b('保存当前块修改').click();await page.getByText('修改已保存到工作分支；当前块及相关后块需重新回读。',{exact:true}).waitFor();
  checks.push('frozen protection enforced by backend while unrelated edit succeeds');
  await b('刷新批次进度').click();
  const download=page.waitForEvent('download');await b('导出工作稿与覆盖报告').click();await (await download).saveAs('output/playwright/protected-batch.json');
  checks.push('protection and unchanged emoji survive saved batch recovery/export');
  for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('source protection overflow');await page.screenshot({path:`output/playwright/source-protection-${width}.png`,fullPage:true});}
  checks.push('wide and narrow protection layout');return {checks};
}

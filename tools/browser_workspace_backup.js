async(page)=>{
 const b=name=>page.getByRole('button',{name,exact:true});const input=name=>page.getByRole('textbox',{name,exact:true});const checks=[];
 await b('开发配对').click();await page.getByLabel('回环地址').fill('http://127.0.0.1:53418');await page.getByLabel('临时会话').fill('fixture-session-browser-only');await b('连接').click();await page.getByText('本地引擎已连接',{exact:true}).waitFor();await b('正式创作室').click();await b('整库备份').click();
 const root='D:\\AIProjects\\InkRealm\\.cache\\';const stamp=Date.now();const target=root+'workspace-backup-ui-'+stamp,restored=root+'workspace-restored-ui-'+stamp;
 await input('新备份目录').fill(target);const confirm=page.getByLabel('确认将全部已保存内容备份到上述新目录',{exact:true});await confirm.check();await input('新备份目录').fill(target+'-changed');if(!await b('创建整库备份').isDisabled())throw new Error('changed destination retained confirmation');await input('新备份目录').fill(target);await confirm.check();await b('创建整库备份').click();await page.getByRole('status').filter({hasText:'完整备份已保存'}).waitFor();checks.push('workspace access without project and fresh destination confirmation');
 await b('校验完整备份').click();await page.getByRole('status').filter({hasText:'备份校验通过'}).waitFor();checks.push('created full backup validates');
 await input('新恢复目录').fill(restored);await page.getByLabel('确认恢复到新目录，并暂停自动任务和旧授权',{exact:true}).check();await b('恢复到新目录').click();await page.getByRole('status').filter({hasText:'已恢复到'}).waitFor();
 await page.getByLabel('确认恢复到新目录，并暂停自动任务和旧授权',{exact:true}).check();await b('恢复到新目录').click();await page.getByRole('alert').filter({hasText:/恢复未完成|已存在/}).waitFor();checks.push('restore succeeds once and existing destination is protected');
 for(const width of [1440,720]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw new Error('backup layout overflow');await page.screenshot({path:`output/playwright/workspace-backup-${width}.png`,fullPage:true});}
 checks.push('wide and narrow layout');return {checks,target,restored};
}

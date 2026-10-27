async (page) => {
  // Continue after browser_smoke.js; events below simulate composition, not a native IME.
  await page.setViewportSize({width:1440,height:1000});
  await page.getByRole('button',{name:'立体陈列',exact:true}).click();
  await page.getByRole('button',{name:'已减少动效',exact:true}).click();
  await page.locator('canvas').waitFor();
  await page.waitForFunction(() => {
    const gl=document.querySelector('canvas')?.getContext('webgl2');
    return gl && gl.getParameter(gl.CURRENT_PROGRAM);
  });
  await page.waitForFunction(() => [...document.querySelectorAll('.reveal')].every(el => Number(getComputedStyle(el).opacity) === 1));
  await page.screenshot({path:'artifacts/library-final.png',fullPage:true});
  await page.getByRole('button',{name:'进入写作室',exact:true}).click();
  const editor=page.getByRole('textbox',{name:'小说正文'});
  await page.getByText('已保存到本机',{exact:true}).waitFor();
  let saves=0;
  await page.route('**/books/*/draft',async route=>{
    if(route.request().method()==='PUT') saves++;
    await route.continue();
  });
  await editor.dispatchEvent('compositionstart',{data:''});
  const expected=(await editor.inputValue())+'\n组合输入完成后再保存。';
  await editor.fill(expected);
  await page.getByRole('button',{name:'返回书库',exact:true}).click();
  if(!await editor.isVisible() || saves!==0) throw new Error('composition allowed save/navigation');
  await editor.dispatchEvent('compositionend',{data:'组合输入完成后再保存。'});
  await page.getByText('已保存到本机',{exact:true}).waitFor();
  if(saves!==1) throw new Error('composition commit not saved once');
  await page.unroute('**/books/*/draft');
  const downloading=page.waitForEvent('download');
  await page.getByRole('button',{name:'导出',exact:true}).click();
  const download=await downloading;
  if(await download.failure()) throw new Error('export failed');
  const readable=await download.createReadStream();
  const chunks=[];
  for await(const chunk of readable) chunks.push(chunk);
  if(Buffer.concat(chunks).toString('utf8')!==expected) throw new Error('export content mismatch');
  await page.getByRole('button',{name:'返回书库',exact:true}).click();
  await page.waitForFunction(() => {
    const gl=document.querySelector('canvas')?.getContext('webgl2');
    return gl && gl.getParameter(gl.CURRENT_PROGRAM);
  });
  const loss=await page.locator('canvas').evaluate(canvas=>{
    const gl=canvas.getContext('webgl2');
    const extension=gl?.getExtension('WEBGL_lose_context');
    if(!extension) return false;
    extension.loseContext();
    return true;
  });
  if(!loss) throw new Error('test environment lacks context-loss extension');
  await page.locator('.flat-books').waitFor();
  await page.getByRole('button',{name:'进入写作室',exact:true}).click();
  await page.getByText('已保存到本机',{exact:true}).waitFor();
  if(await editor.inputValue()!==expected) throw new Error('fallback lost editor access or draft');
  return {passed:['synthetic composition blocks save and leave','composition end persists','TXT export exact content','WebGL context loss fallback'],nativeIME:false};
}

// Capture comparable viewports from an already-running, identified release.
// Each page uses a new browser context; POST/PATCH requests are never allowed.
import { chromium } from '@playwright/test';
import { parseArgs } from 'node:util';
import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';

const {values:{side,out}}=parseArgs({options:{side:{type:'string'},out:{type:'string'}}});
assert.ok(['before','after'].includes(side) && out);
const old=side==='before', base='http://127.0.0.1:'+(old?8765:8766);
const version=(await (await fetch(base+'/api/health')).json()).build_id;
assert.equal(version,old?'0.7.0-r1':'0.7.0-r2');
await mkdir(out,{recursive:true});
const browser=await chromium.launch({channel:'msedge',headless:true});
const report={version,checks:[]};
try {
  for(const [name,route,width,height,theme] of [
    ['home','dashboard',1440,900,'light'],['dark','dashboard',1440,900,'dark'],
    ['tools','tools',1440,900,'light'],['mobile','dashboard',390,844,'light'],
    ['mobile-tools','tools',390,844,'light']
  ]){
    const ctx=await browser.newContext({viewport:{width,height},reducedMotion:'reduce',deviceScaleFactor:1});
    try{
      await ctx.addInitScript(value=>localStorage.setItem('structuralab.theme',value),theme);
      const page=await ctx.newPage(),errors=[];
      page.on('pageerror',e=>errors.push(e.message));
      await page.route('**/*',async r=>{
        if (!['GET','HEAD','OPTIONS'].includes(r.request().method())) {errors.push('Unexpected write');return r.abort();}
        return r.continue();
      });
      await page.goto(base+'/#'+route,{waitUntil:'networkidle'});
      if(route==='dashboard') await page.getByRole('button',{name:'上传文件',exact:true}).waitFor();
      else await page.getByLabel('搜索工具',{exact:true}).waitFor();
      await page.waitForFunction(()=>document.querySelector('.project-select select, select[aria-label="当前项目"]')?.value ||
        Array.from(document.querySelectorAll('select')).some(s=>s.value && s.options.length && s.getAttribute('aria-label')==='当前项目'));
      await page.evaluate(()=>document.fonts.ready);
      const dims=await page.evaluate(()=>({width:innerWidth,scrollWidth:document.documentElement.scrollWidth,theme:document.documentElement.dataset.theme}));
      assert.equal(dims.theme,theme);assert.ok(dims.scrollWidth<=width+1);assert.deepEqual(errors,[]);
      await page.screenshot({path:path.join(out,side+'-'+name+'.png'),animations:'disabled'});
      report.checks.push({name,width,height,...dims});
      if(!old && name==='home'){
        const plate=page.getByRole('figure',{name:/参考图：1CRN/});
        await page.emulateMedia({reducedMotion:'no-preference'});
        await plate.screenshot({path:path.join(out,'trace.png')});
        await plate.getByRole('button',{name:'残基定位',exact:true}).click();
        const slider=plate.getByRole('slider',{name:'参考图残基'});
        await slider.focus();
        await slider.press('Home');
        await plate.screenshot({path:path.join(out,'residue-01.png')});
        for(let n=2;n<=46;n++){
          await slider.press('ArrowRight');
          if(n%3===1||n===46)await plate.screenshot({path:path.join(out,'residue-'+String(n).padStart(2,'0')+'.png')});
        }
        await slider.press('End');
        assert.equal(await slider.inputValue(),'46');
        await plate.getByRole('button',{name:'主链轨迹',exact:true}).click();
        report.referenceRange=[1,46];
      }
    }finally{await ctx.close();}
  }
}finally{await browser.close();}
await writeFile(path.join(out,side+'.json'),JSON.stringify(report,null,2));

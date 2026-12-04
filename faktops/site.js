(() => {
'use strict';
const dialog=document.getElementById('pilot-dialog'), form=document.getElementById('pilot-form');
if(dialog && form){
 const status=document.getElementById('form-status'), submit=form.querySelector('button[type="submit"]');
 let lastTrigger=null, pending=false;
 document.querySelectorAll('[data-open]').forEach(button=>button.addEventListener('click',()=>{
  lastTrigger=button;
  if(button.dataset.scenario && [...form.elements.scenario.options].some(o=>o.value===button.dataset.scenario)) form.elements.scenario.value=button.dataset.scenario;
  if(!dialog.open) dialog.showModal();
 }));
 dialog.querySelector('.close').addEventListener('click',()=>dialog.close());
 dialog.addEventListener('click',e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close();}});
 dialog.addEventListener('close',()=>lastTrigger?.focus());
 form.addEventListener('submit',async e=>{
  e.preventDefault(); if(pending || !form.reportValidity())return;
  pending=true; submit.disabled=true; submit.textContent='Отправляем…'; status.dataset.state=''; status.textContent='Отправка заявки…';
  const data=Object.fromEntries(new FormData(form)); const controller=new AbortController(); const timer=setTimeout(()=>controller.abort(),25000);
  try{
   const response=await fetch(form.action,{method:'POST',headers:{'Content-Type':'application/json','Accept':'application/json'},body:JSON.stringify(data),signal:controller.signal});
   const result=await response.json();
   if(!response.ok||result.ok!==true)throw new Error(typeof result.error==='string'?result.error:'');
   form.reset(); status.dataset.state='success'; status.textContent='Заявка сохранена. Спасибо! Проведём бесплатный анализ сайта и свяжемся с вами по указанному контакту.';
   window.dispatchEvent(new Event('faktops-lead-accepted'));
  }catch(error){status.dataset.state='error'; status.textContent='Не удалось подтвердить отправку. '+(error.message && error.message.length<160 && !/JSON|Unexpected|fetch|abort/i.test(error.message)?error.message+' ':'')+'Попробуйте позже или напишите в Telegram @Pavel_Architect.';}
  finally{clearTimeout(timer);pending=false;submit.disabled=false;submit.textContent='Получить бесплатный анализ';}
 });
}
const filters=[...document.querySelectorAll('[data-filter]')], cards=[...document.querySelectorAll('[data-category]')];
if(filters.length){
 function filterCases(category){let n=0;filters.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.filter===category)));cards.forEach(c=>{c.hidden=category!=='all'&&c.dataset.category!==category;if(!c.hidden)n++;});document.getElementById('count').textContent='Показано: '+n+' из '+cards.length;}
 filters.forEach(b=>b.addEventListener('click',()=>filterCases(b.dataset.filter)));document.querySelectorAll('[data-jump]').forEach(a=>a.addEventListener('click',()=>filterCases('all')));
}
const examples={
 done:['Исполнение подтверждено','Журнал телефонии: исходящий звонок в 17:42, разговор состоялся.','Действие: закрыть проверку обратного звонка.'],
 missed:['Нарушение подтверждено в рамках правила','Срок истёк; согласованные каналы и журнал исходящих проверены; обратного звонка не найдено.','Действие: передать ответственному для проверки причины и связи с клиентом.'],
 unknown:['Требует проверки','В журнале звонков нет подтверждения. Другие каналы связи недоступны.','Действие: проверить остальные каналы. Не считать нарушение доказанным.']
};
document.querySelectorAll('[data-demo]').forEach(b=>b.addEventListener('click',()=>{const values=examples[b.dataset.demo];document.querySelectorAll('[data-demo]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));['demo-verdict','demo-evidence','demo-action'].forEach((id,i)=>document.getElementById(id).textContent=values[i]);}));
})();
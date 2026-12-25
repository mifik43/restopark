'use strict';
// Stable cart identity: product and sorted option IDs, so retry payloads remain stable.
window.variantKey = (id, ids=[]) => String(id)+':'+(Array.isArray(ids)?ids:[]).map(Number).sort((a,b)=>a-b).join(',');
window.chooseModifiers = function(item, chosen) {
    const groups=(item.modifier_groups||[]).filter(g=>g.active!==false);
    if(!groups.length){chosen({modifier_ids:[],modifier_names:[],price:Number(item.price)});return;}
    const dialog=document.createElement('dialog');
    dialog.style.cssText='max-width:min(94vw,480px);width:100%;padding:20px;border:1px solid #bbb;border-radius:12px;background:#fff;color:#222;max-height:85vh;overflow:auto;box-sizing:border-box';
    const make=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
    const title=make('h2',item.name);title.id='modifier-title';dialog.setAttribute('aria-labelledby',title.id);dialog.append(title);
    const form=make('form'); const rows=[];
    groups.forEach((g,index)=>{
        const set=make('fieldset');set.style.cssText='margin:.75rem 0;padding:10px;border:1px solid #ccc;border-radius:8px';
        const min=Number(g.min_select),max=Number(g.max_select);
        set.append(make('legend',g.name+' ('+min+'–'+max+')'));
        const options=(g.options||[]).filter(o=>o.active!==false);
        const inputs=options.map(o=>{
            const label=make('label');label.style.cssText='display:flex;align-items:center;gap:8px;padding:8px 0';
            const input=make('input');input.type=min===1&&max===1?'radio':'checkbox';input.name='modifier-group-'+index;input.value=String(o.id);label.append(input,make('span',o.name+(Number(o.price_delta)?' ('+(Number(o.price_delta)>0?'+':'')+o.price_delta+' ₽)':'')));set.append(label);return {input,o};
        });
        rows.push({min,max,inputs});form.append(set);
    });
    const error=make('p'), total=make('p');error.setAttribute('role','alert');error.style.color='#a62323';
    const add=make('button','Добавить в заказ');add.type='submit';const cancel=make('button','Отмена');cancel.type='button';cancel.style.marginLeft='8px';cancel.onclick=()=>dialog.close();
    function selection(){return rows.flatMap(r=>r.inputs.filter(x=>x.input.checked).map(x=>x.o));}
    function update(){const valid=rows.every(r=>{const n=r.inputs.filter(x=>x.input.checked).length;return n>=r.min&&n<=r.max;});const price=Number(item.price)+selection().reduce((sum,o)=>sum+Number(o.price_delta),0);total.textContent='Цена: '+price+' ₽';add.disabled=!valid;error.textContent=valid?'':'Выберите допустимое количество вариантов в каждой группе.';}
    form.addEventListener('change',update);form.onsubmit=e=>{e.preventDefault();update();if(add.disabled)return;const selected=selection();chosen({modifier_ids:selected.map(o=>Number(o.id)).sort((a,b)=>a-b),modifier_names:selected.map(o=>o.name),price:Number(item.price)+selected.reduce((sum,o)=>sum+Number(o.price_delta),0)});dialog.close();};
    form.append(total,error,add,cancel);dialog.append(form);dialog.addEventListener('close',()=>dialog.remove(),{once:true});document.body.append(dialog);update();dialog.showModal();
};

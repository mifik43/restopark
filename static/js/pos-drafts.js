'use strict';
// Each draft belongs to a visit, not to the physical table. Session storage
// is per tab and per staff account; no guest QR, payment or session secrets.
(() => {
    const LIMIT=20, id=value=>Number.isSafeInteger(value)&&value>0&&value<=2147483647;
    const validKey=value=>typeof value==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value);
    function clean(d){
        if(!d||!id(d.tableId)||!id(d.visitId)||!Array.isArray(d.items)||!d.items.length||d.items.length>100)return null;
        if(d.key!=null&&!validKey(d.key))return null;
        const items=[];
        for(const x of d.items){
            if(!x||!id(x.id)||!Number.isInteger(x.quantity)||x.quantity<1||x.quantity>100||
                !Number.isInteger(x.price)||x.price<0||x.price>2147483647||typeof x.name!=='string'||x.name.length>240)return null;
            const mods=x.modifier_ids??[],names=x.modifier_names??[],course=x.course_number??1;
            if(!Array.isArray(mods)||mods.length>60||!mods.every(id)||new Set(mods).size!==mods.length||
                !Array.isArray(names)||names.length>60||!names.every(n=>typeof n==='string'&&n.length<=240)||
                !Number.isInteger(course)||course<1||course>6)return null;
            items.push({id:x.id,quantity:x.quantity,price:x.price,name:x.name,modifier_ids:[...mods],modifier_names:[...names],course_number:course});
        }
        // Never allow corrupted storage to turn two lines into one silently.
        const keys=items.map(x=>JSON.stringify([x.id,[...x.modifier_ids].sort((a,b)=>a-b),x.course_number]));
        if(new Set(keys).size!==keys.length)return null;
        return {visitId:d.visitId,tableId:d.tableId,items,key:d.key??null};
    }
    function create(storage,staffId){
        const legacy='restopark-pos-draft-v1-'+staffId, current='restopark-pos-drafts-v2-'+staffId;
        const drafts=new Map();let selected=null,failed=false,needsMigration=false;
        try{
            const raw=storage.getItem(current);
            if(raw!==null){
                const parsed=JSON.parse(raw);
                if(parsed&&Array.isArray(parsed.drafts)&&parsed.drafts.length<=LIMIT){
                    for(const rawDraft of parsed.drafts){const d=clean(rawDraft);if(d)drafts.set(d.visitId,d);}
                    selected=id(parsed.selected)?parsed.selected:null;
                    needsMigration=storage.getItem(legacy)!==null;
                }
            }else{
                const d=clean(JSON.parse(storage.getItem(legacy)||'null'));
                if(d){drafts.set(d.visitId,d);selected=d.visitId;needsMigration=true;}
            }
        }catch(_){failed=true;}
        function flush(){
            try{
                if(!drafts.size&&selected==null){
                    // Delete stale v1 first: a partial cleanup must not resurrect
                    // a previously migrated/removed draft on the next reload.
                    storage.removeItem(legacy);needsMigration=false;storage.removeItem(current);
                }else{
                    storage.setItem(current,JSON.stringify({selected,drafts:[...drafts.values()]}));
                    if(needsMigration){storage.removeItem(legacy);needsMigration=false;}
                }
                failed=false;return true;
            }catch(_){failed=true;return false;}
        }
        if(needsMigration)flush();
        return {
            get limit(){return LIMIT;},get failed(){return failed;},get selected(){return selected;},
            get(visitId){return drafts.get(visitId)||null;},list(){return [...drafts.values()];},
            canAdd(visitId){return drafts.has(visitId)||drafts.size<LIMIT;},
            select(visitId){selected=id(visitId)?visitId:null;return flush();},
            save(d){
                const item=clean(d);
                if(!item||(!drafts.has(item.visitId)&&drafts.size>=LIMIT))return false;
                drafts.set(item.visitId,item);selected=item.visitId;return flush();
            },
            remove(visitId){drafts.delete(visitId);return flush();},
            clear(){drafts.clear();selected=null;return flush();}
        };
    }
    window.POSDrafts={create};
})();

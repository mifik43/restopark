'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {test}=require('node:test');
const sandbox={window:{}};vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/reservation-calendar.js'),'utf8'),sandbox);
const {signature,responseMatches}=sandbox.window.ReservationCalendar;
const scope={day:'2026-12-30',state:'pending',tableId:'1',page:1};
const row={id:1,table_id:1,revision:0,guest_name:'Synthetic',status:'booked',starts_at:'2026-12-29T23:00',ends_at:'2026-12-30T01:00'};
const data={day:scope.day,page:1,local_now:'2026-12-29T23:30',tables:[],reservations:[row],more:false};
test('calendar signatures bind date, status, table and page',()=>{
    assert.notEqual(signature(scope),signature({...scope,page:2}));
    assert.notEqual(signature(scope),signature({...scope,state:'all'}));
    assert.notEqual(signature(scope),signature({...scope,tableId:'2'}));
    assert.notEqual(signature(scope),signature({...scope,day:'2026-12-31'}));
});
test('wrong context and out-of-day rows are not actionable; cross-midnight works',()=>{
    assert.equal(responseMatches(scope,data),true);
    for(const bad of [{...data,day:'2026-12-31'},{...data,page:2},{...data,reservations:[{...row,table_id:2}]},{...data,reservations:[{...row,status:'cancelled'}]},{...data,reservations:[{...row,ends_at:'2026-12-30T00:00'}]},{...data,reservations:[{...row,starts_at:'2026-12-31T01:00'}]},{...data,reservations:[row,row]}])assert.equal(responseMatches(scope,bad),false);
    assert.equal(responseMatches(scope,{...data,reservations:[]}),true);
});

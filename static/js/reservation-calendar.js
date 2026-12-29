'use strict';
(() => {
    const id=value=>Number.isSafeInteger(value)&&value>0&&value<=2147483647;
    const time=value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value);
    function signature(scope){return JSON.stringify([scope.day,scope.state,scope.tableId,scope.page]);}
    function responseMatches(scope,data){
        if(!data||data.day!==scope.day||data.page!==scope.page||!Array.isArray(data.reservations)||!Array.isArray(data.tables)||typeof data.more!=='boolean'||!time(data.local_now))return false;
        const statuses=scope.state==='all'?['booked','arrived','seated','completed','cancelled','no_show']:scope.state==='pending'?['booked','arrived']:[scope.state];
        const seen=new Set();
        for(const row of data.reservations){
            if(!row||!id(row.id)||seen.has(row.id)||!id(row.table_id)||!Number.isSafeInteger(row.revision)||row.revision<0||!time(row.starts_at)||!time(row.ends_at)||typeof row.guest_name!=='string'||!statuses.includes(row.status))return false;
            if(scope.tableId&&String(row.table_id)!==scope.tableId)return false;
            // Cross-midnight bookings belong to every intersected local day;
            // a booking ending at 00:00 belongs only to the preceding day.
            if(row.starts_at.slice(0,10)>scope.day||row.ends_at<=scope.day+'T00:00')return false;
            seen.add(row.id);
        }
        return true;
    }
    window.ReservationCalendar={signature,responseMatches};
})();

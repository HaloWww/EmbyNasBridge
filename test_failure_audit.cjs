// Synthetic local claims only; no task creation, list, update, or delete.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const h='a'.repeat(40),h2='b'.repeat(40),h3='c'.repeat(40);
const n='d'.repeat(32),n2='e'.repeat(32),n3='f'.repeat(32),n4='1'.repeat(32);
const items=new Map([['claim-'+n,'10'],['claim-'+n2,'20'],['claim-'+n3,'30'],['claim-'+n4,'40'],['unrelated','99']]);
const rows={
 '10':{id:'10',status:'error',protocol:'ed2k',progress:{downloaded:0},meta:{opts:{path:'T:\\Downloads\\'+h},res:{files:[]}},name:'PRIVATE SOURCE'},
 '20':{id:'20',status:'error',protocol:'ed2k',progress:{downloaded:0},meta:{opts:{path:'T:\\Downloads\\'+h2},res:{files:[]}}},
 '30':{id:'30',status:'error',protocol:'ed2k',progress:{downloaded:0},meta:{opts:{path:'C:\\unrelated'},res:{files:[]}}},
 '40':{id:'40',status:'running',protocol:'ed2k',progress:{downloaded:123},meta:{opts:{path:'T:\\Downloads\\'+h3},res:{files:[]}}}
};
const queries=[],reports=[];
const forbidden=()=>{throw Error('unexpected native mutation or all-list')};
const ctx={TextEncoder,AbortController,Uint8Array,Date,setTimeout,clearTimeout,document:{querySelector:()=>({})},
 localStorage:{getItem:k=>items.get(k),get length(){return items.size},key:i=>Array.from(items.keys())[i]},
 xunlei:{tasks:{detail:async({id})=>{queries.push(id);return rows[id]},create:forbidden,delete:forbidden,update:forbidden,list:forbidden}}};
vm.runInNewContext(fs.readFileSync('agent.js','utf8').replace(/run\(\);\s*$/,''),ctx);
ctx.api=async p=>{reports.push(p);return {}};
(async()=>{
 await ctx.inspectFailure({h,nonce:n,tid:'10',ed2k:true});
 await ctx.inspectFailure({h,nonce:n,tid:'20',ed2k:true});
 await ctx.inspectFailure({h,nonce:n3,tid:'30',ed2k:true});
 await ctx.inspectUnmatched([{tid:'10'},{tid:'40'}]);
 assert.deepEqual(Array.from(reports,x=>[x.op,x.status,x.received]),[
 ['failureAuditReport','error',0],['failureAuditReport','unverified',null],
 ['failureAuditReport','unverified',null],['failureAuditDiscover','error',0]]);
 assert.equal(reports.at(-1).h,h2);assert(!queries.includes('40'));
 assert(!JSON.stringify(reports).includes('PRIVATE SOURCE'));assert(!JSON.stringify(reports).includes('C:\\unrelated'));
 console.log('PASS bound failed claim, mismatched nonce/path, local unmatched error only; never list/create/update/delete or upload names');
})().catch(e=>{console.error(e);process.exitCode=1});

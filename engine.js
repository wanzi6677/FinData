function metrics(a){
 if(!a.length)return null
 let peak=a[0],dd=0,mean=0,m2=0
 for(let i=1;i<a.length;i++){
  peak=Math.max(peak,a[i]);dd=Math.max(dd,1-a[i]/peak)
  const r=a[i]/a[i-1]-1,delta=r-mean
  mean+=delta/i;m2+=delta*(r-mean)
 }
 return {ret:a.at(-1)/a[0]-1,dd,vol:a.length<3?null:Math.sqrt(m2/(a.length-2)*252)}
}
// At close t, execute only the signal computed after the previous close.
function simulate(rows,period,fee){
 let value=1,held=0,signal=0,sum=0,turns=0
 return rows.map(([date,open,high,low,close,volume],i)=>{
  if(i)value*=1+held*(close/rows[i-1][4]-1)
  const action=signal-held
  if(action){value*=1-fee/10000;turns++}
  held=signal;sum+=close
  if(i>=period)sum-=rows[i-period][4]
  const ma=i+1>=period?sum/period:null
  signal=ma!==null&&close>ma+1e-10?1:0
  return {date,open,high,low,close,volume,ma,value,held,action,turns,base:close/rows[0][4]}
 })
}
if(typeof module!=='undefined')module.exports={metrics,simulate}

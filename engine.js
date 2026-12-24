function metrics(a){
 if(!a.length)return null
 let peak=0,dd=0,mean=0,m2=0,episode=null
 for(let i=1;i<a.length;i++){
  if(a[i]>=a[peak])peak=i
  const loss=1-a[i]/a[peak]
  if(loss>dd){
   dd=loss
   episode={peak,trough:i,recovery:null}
  }else if(episode&&episode.recovery===null&&a[i]>=a[episode.peak]){
   episode.recovery=i
  }
  const r=a[i]/a[i-1]-1,delta=r-mean
  mean+=delta/i;m2+=delta*(r-mean)
 }
 return {ret:a.at(-1)/a[0]-1,dd,episode,vol:a.length<3?null:Math.sqrt(m2/(a.length-2)*252)}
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
// Both inputs cover the selected interval. Consecutive means adjacent in the sample calendar.
function gaps(calendar,observed){
 const ranges=[]
 let gap=null
 for(const date of calendar){
  if(observed.has(date)){gap=null;continue}
  if(!gap){
   gap={start:date,end:date,count:0}
   ranges.push(gap)
  }
  gap.end=date
  gap.count++
 }
 return ranges
}
if(typeof module!=='undefined')module.exports={metrics,simulate,gaps}

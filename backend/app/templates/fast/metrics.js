const data=[[820,14],[940,25],[580,11],[740,15],[840,20],[950,15],[870,22],[960,20],[820,19],[1100,24],[810,20],[1200,23],[980,22],[1380,31]];
const period=document.querySelector('select');
function draw(){
  const rows=data.slice(-Number(period.value));
  const sum=i=>rows.reduce((total,row)=>total+row[i],0);
  document.querySelector('#revenue').textContent='$'+sum(0);
  document.querySelector('#orders').textContent=sum(1);
  document.querySelector('#average').textContent='$'+(sum(0)/sum(1)).toFixed(2);
  const chart=document.querySelector('#chart');chart.replaceChildren();
  rows.forEach(([amount,count],i)=>{
    const label=document.createElement('small');
    label.textContent='Day '+(i+1)+' · $'+amount+' / '+count+' orders';
    chart.append(label);
    [amount,count].forEach((value,j)=>{
      const bar=document.createElement('div');
      bar.style.cssText='height:7px;border-radius:4px;margin:4px 0;background:'+(j?'#688ada':'#174a43');
      bar.style.width=(100*value/Math.max(...rows.map(r=>r[j])))+'%';chart.append(bar);
    });
  });
}
period.onchange=draw;draw();

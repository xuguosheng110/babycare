import json,time,threading
from babycare.frame_queue import LatestFrameQueue,QueuedFrame
out=[]
for fps in (3,5):
 q=LatestFrameQueue(max_age_s=.25);done=threading.Event();seen=[];errors=[];t0=time.monotonic()
 def produce():
  try:
   for i in range(40):
    now=time.monotonic();assert q.offer(QueuedFrame(str(i),1000+i/20,now),clock_mapping_valid=True)
    time.sleep(max(0,t0+(i+1)/20-time.monotonic()))
  except BaseException as e:errors.append(type(e).__name__)
  finally:done.set()
 def consume():
  try:
   while not done.is_set() or q.stats()['pending']:
    f=q.take()
    if f:seen.append({'index':int(f.frame_id),'age_s':time.monotonic()-f.captured_monotonic_s})
    time.sleep(1/fps)
  except BaseException as e:errors.append(type(e).__name__)
 a=threading.Thread(target=produce);b=threading.Thread(target=consume);a.start();b.start();a.join(5);b.join(5)
 assert not a.is_alive() and not b.is_alive() and not errors
 s=q.stats();assert s['accepted']==40 and s['pending']==0 and s['replaced']>0
 assert s['accepted']==s['delivered']+s['replaced']+s['expired']
 assert all(y['index']>x['index'] for x,y in zip(seen,seen[1:]));assert all(x['age_s']<.25 for x in seen)
 # Explicit decoder/inference stall: real monotonic deadline after insertion.
 now=time.monotonic();assert q.offer(QueuedFrame('after-stall',2000,now),clock_mapping_valid=True)
 time.sleep(.3);assert q.take() is None
 out.append({'consumer_target_fps':fps,'elapsed_s':time.monotonic()-t0,'delivered':seen,'before_stall':s,'after_stall':q.stats(),'input_kind':'synthetic metadata only','model_inference':False})
print(json.dumps(out))

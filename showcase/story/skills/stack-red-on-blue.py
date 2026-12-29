import math
S=0.04
# arm + camera geometry, fitted from 33 sightings of the blocks (0.8 px rms); block side = 0.04 sets the scale
P=[0.00104,0.17024,0.04334,0.24475,0.23214,-0.00042,0.10499,-0.01416,0.11006,0.00002,0.59153,0.00142,449.533]
TIP=0.2465
J6=["shoulder_pan","shoulder_lift","elbow_flex","wrist_roll","wrist_flex","gripper_roll"]
LIM=[1,1,1.4,1.5,1.6,1.5]
def mm(A,B): return [[sum(A[i][k]*B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
def mv(A,v): return [A[i][0]*v[0]+A[i][1]*v[1]+A[i][2]*v[2] for i in range(3)]
def Rx(a):
    c,s=math.cos(a),math.sin(a); return [[1,0,0],[0,c,-s],[0,s,c]]
def Ry(a):
    c,s=math.cos(a),math.sin(a); return [[c,0,s],[0,1,0],[-s,0,c]]
def Rz(a):
    c,s=math.cos(a),math.sin(a); return [[c,-s,0],[s,c,0],[0,0,1]]
def hand(q):
    r0,H,ax,az,bx,bz=P[:6]
    R=Rz(-q[0]); p=mv(R,[r0,0,0]); p[2]+=H
    R=mm(R,Ry(-q[1])); d=mv(R,[ax,0,az]); p=[p[i]+d[i] for i in range(3)]
    R=mm(R,Ry(-q[2])); d=mv(R,[bx,0,bz]); p=[p[i]+d[i] for i in range(3)]
    R=mm(mm(mm(R,Rx(-q[3])),Ry(-q[4])),Rx(-q[5]))
    return R,p
def tip(q):
    R,p=hand(q); return [p[i]+R[i][0]*TIP for i in range(3)]
def cam(q):
    R,p=hand(q)
    d=mv(R,P[6:9]); c=[p[i]+d[i] for i in range(3)]
    return mm(R,mm(Rz(P[9]),mm(Ry(P[10]),Rx(P[11])))),c
def proj(C,w):
    R,c=C; d=[w[i]-c[i] for i in range(3)]
    v=[R[0][j]*d[0]+R[1][j]*d[1]+R[2][j]*d[2] for j in range(3)]
    z=max(v[0],0.01)
    return (320-P[12]*v[1]/z, 240-P[12]*v[2]/z)
def ground(C,u,v,h):
    R,c=C; d=mv(R,[1,(320-u)/P[12],(240-v)/P[12]])
    k=(h-c[2])/min(d[2],-0.05); return c[0]+k*d[0],c[1]+k*d[1]
def half(ps):
    h=[]
    for p in ps:
        while len(h)>1 and (h[-1][0]-h[-2][0])*(p[1]-h[-2][1])-(h[-1][1]-h[-2][1])*(p[0]-h[-2][0])<=0: h.pop()
        h.append(p)
    return h
def feat(C,b,z0):
    # silhouette of a block at (x,y,yaw), underside at z0: centroid, box, size
    x,y,a=b[:3]; c,s=math.cos(a)*S/2,math.sin(a)*S/2
    pts=[]
    for u,v in ((1,1),(1,-1),(-1,1),(-1,-1)):
        for z in (z0,z0+S): pts.append(proj(C,(x+u*c-v*s,y+u*s+v*c,z)))
    pts.sort()
    h=half(pts)[:-1]+half(pts[::-1])[:-1]
    A=cx=cy=0.0; x0,y0=h[0]
    for i in range(len(h)):
        x1,y1=h[i][0]-x0,h[i][1]-y0; x2,y2=h[(i+1)%len(h)][0]-x0,h[(i+1)%len(h)][1]-y0
        k=x1*y2-x2*y1; A+=k; cx+=(x1+x2)*k; cy+=(y1+y2)*k
    A=A or 1e-9
    xs=[p[0] for p in h]; ys=[p[1] for p in h]
    return [x0+cx/(3*A),y0+cy/(3*A),min(xs),max(xs),min(ys),max(ys),math.sqrt(abs(A)/2)]
def solve(A,b):
    n=len(b); M=[A[i][:]+[b[i]] for i in range(n)]
    for i in range(n):
        p=max(range(i,n),key=lambda r:abs(M[r][i])); M[i],M[p]=M[p],M[i]
        if abs(M[i][i])<1e-14: M[i][i]=1e-14
        for r in range(i+1,n):
            f=M[r][i]/M[i][i]
            for c in range(i,n+1): M[r][c]-=f*M[i][c]
    x=[0]*n
    for i in range(n-1,-1,-1): x[i]=(M[i][n]-sum(M[i][c]*x[c] for c in range(i+1,n)))/M[i][i]
    return x
def lm(fun,x,scale,iters):
    lam=1e-2; r=fun(x); e=sum(v*v for v in r); n=len(x)
    for it in range(iters):
        J=[]
        for j in range(n):
            y=x[:]; h=1e-3*scale[j]; y[j]+=h; ry=fun(y); J.append([(ry[k]-r[k])/h*scale[j] for k in range(len(r))])
        A=[[sum(a*b for a,b in zip(J[i],J[j])) for j in range(n)] for i in range(n)]
        g=[sum(a*b for a,b in zip(J[i],r)) for i in range(n)]
        done=True
        for t in range(8):
            B=[row[:] for row in A]
            for i in range(n): B[i][i]=B[i][i]*(1+lam)+1e-6
            d=solve(B,[-v for v in g]); y=[x[i]+d[i]*scale[i] for i in range(n)]
            ry=fun(y); ey=sum(v*v for v in ry)
            if ey<e:
                imp=(e-ey)/(e+1e-9); x,r,e=y,ry,ey; lam=max(lam*0.2,1e-9); done=imp<1e-5; break
            lam*=5
        if done: break
    return x,e
def fit(obs,z0=0.0,free=False):
    def fun(x):
        z=x[3] if free else z0; r=[]
        for C,f in obs:
            for a,b in zip(feat(C,x,z),f):
                d=a-b; r.append(d if abs(d)<8 else math.copysign(math.sqrt(16*abs(d)-64),d))
        return r
    best=None
    gx,gy=ground(obs[0][0],obs[0][1][0],obs[0][1][1],z0+S/2)
    for a in (0.0,0.4,0.8,1.2):
        x,e=lm(fun,[gx,gy,a]+([z0] if free else []),[.02,.02,.4,.02],25)
        if best is None or e<best[1]: best=(x,e)
    return best[0],math.sqrt(best[1]/(7*len(obs)))
def wrap(a,m): return (a+m/2)%m-m/2
def ik(x,y,z,g):
    # gripper straight down, fingertips at x,y,z
    r=math.hypot(x,y)-P[0]; h=z+TIP-P[1]
    l1=math.hypot(P[2],P[3]); a1=math.atan2(P[3],P[2]); l2=P[4]
    c=(r*r+h*h-l1*l1-l2*l2)/(2*l1*l2)
    if abs(c)>1: return None
    b=-math.acos(c)
    t1=math.atan2(h,r)-math.atan2(l2*math.sin(b),l1+l2*math.cos(b))
    lift=t1-a1; elbow=t1+b-lift
    q=[-math.atan2(y,x),lift,elbow,0.0,-math.pi/2-lift-elbow,g]
    q[4]=max(-1.59,q[4])
    if any(abs(v)>l for v,l in zip(q,LIM)): return None
    return q
def chk(A,r):
    A["n"]+=1
    if not r.get("ok"):
        print("move:",r.get("error"),r.get("message"))
        if r.get("error") not in ("not_reached","clamped"): raise RuntimeError("%s %s"%(r.get("error"),r.get("message")))
def meas(A):
    j=A["k"].observe()["joints"]; return [j[n] for n in J6]
def go(A,q,fine=0,wait=0.6):
    if q is None: raise RuntimeError("a target is out of the arm's reach")
    B=A["b"]
    for i in range(fine+1):
        chk(A,A["k"].move_joints([max(-l,min(l,a+b)) for a,b,l in zip(q,B,LIM)]))
        A["k"].wait(wait); m=meas(A)
        for j in range(6): B[j]=max(-.08,min(.08,B[j]+0.9*(q[j]-m[j])))
        if max(abs(a-b) for a,b in zip(q,m))<0.004: break
    return m
def grip(A,v,settle=1.2):
    chk(A,A["k"].set_gripper(v,settle)); return A["k"].observe()["gripper_measured"]
def see(A,st):
    C=cam(meas(A))
    for c in ("red","blue"):
        bl=A["k"].find_color(c).get("blobs") or []
        if not bl: continue
        b=bl[0]
        if b["left"]>1 and b["right"]<638 and b["top"]>1 and b["bottom"]<229 and b["pixels"]>800 and (len(bl)<2 or bl[1]["pixels"]<40):
            st[c].append((C,[b["x"],b["y"],b["left"]-.5,b["right"]+.5,b["top"]-.5,b["bottom"]+.5,math.sqrt(b["pixels"])]))
        else: st["part"][c]=ground(C,b["x"],b["y"],S/2)
POST=[(-.03,-.10,-1.40),(-.10,.03,-1.45),(.08,-.22,-1.30),(-.10,-.02,-1.25),(.05,.0,-1.5),(-.2,.05,-1.5),(-.05,-.2,-1.1),(-.2,.25,-1.45),(.0,-.05,-1.1),(-.15,-.05,-1.0),(.1,-.15,-1.15)]
def views(T,n,cap=30):
    # poses from which the model says all of T [(x,y,yaw,z0)] are seen whole, spread out
    c=[]
    for i,(l,e,f) in enumerate(POST):
        for k in range(-16,17):
            for g in (0,-.5,.5):
                q=[k*.06,l,e,0,f,g]; C=cam(q); m=1e9
                for t in T:
                    F=feat(C,t,t[3]); m=min(m,F[2]-25,615-F[3],F[4]-15,215-F[5])
                    if m<0: break
                if m>0: c.append((min(m,cap),i,q))
    out=[]
    while c and len(out)<n:
        def sc(a):
            return a[0]+min([200]+[25*(a[1]!=o[1])+60*min(abs(a[2][0]-o[2][0]),.4)+30*min(1,abs(a[2][5]-o[2][5])) for o in out])
        b=max(c,key=sc); out.append(b); c.remove(b)
    return [o[2] for o in out]
def new(): return {"red":[],"blue":[],"part":{}}
def scan(A,st,need):
    for p in (0,-.3,.3,-.65,.65):
        l,e,f=POST[0]
        go(A,[p,l,e,0,f,0]); see(A,st)
        for t in range(3):
            # a block seen cut off by the frame or the fingers: turn to it
            miss=[c for c in need if not st[c] and c in st["part"]]
            if not miss: break
            x,y=st["part"].pop(miss[0]); v=views([[x,y,0.4,0.0]],1,80)
            if v: go(A,v[0]); see(A,st)
        if all(st[c] for c in need): return True
    return False
def locate(A):
    st=new()
    if not scan(A,st,("red","blue")): return None,st
    t=[fit(st[c])[0][:3]+[0.0] for c in ("red","blue")]
    vs=views(t,3)
    if len(vs)<2: vs=views(t[:1],2)+views(t[1:],2)
    for q in vs: go(A,q); see(A,st)
    return {c:fit(st[c]) for c in ("red","blue")},st
def pick_place(A,red,blue):
    k=A["k"]; opts=[]
    p=-math.atan2(red[1],red[0])
    for i in range(-2,3):
        g=wrap(red[2]+p,math.pi/2)+i*math.pi/2
        if abs(g)>1.45: continue
        psi=math.pi/2+g-p; m=9
        for s in (-1,1):
            for w in (-.018,0,.018):
                x=red[0]+s*.045*math.cos(psi)-w*math.sin(psi)-blue[0]; y=red[1]+s*.045*math.sin(psi)+w*math.cos(psi)-blue[1]
                ca,sa=math.cos(blue[2]),math.sin(blue[2])
                m=min(m,max(abs(x*ca+y*sa),abs(y*ca-x*sa))-S/2)
        opts.append((min(m,.03)-.003*abs(g),m,g))
    _,m,g=max(opts); print("grasp roll %.2f clearance %.3f"%(g,m))
    x,y=red[0],red[1]; Z=.014
    k.note("picking up the red block")
    grip(A,0.85 if m>.015 else 0.7,.5)
    for z,fi in ((.10,0),(.055,1),(Z,2)): go(A,ik(x,y,z,g),fi)
    print("tip",[round(v,4) for v in tip(meas(A))],"want",x,y,Z)
    w=grip(A,0.0); print("grip closed",w)
    if w<-.030: grip(A,1.0); go(A,ik(x,y,.10,g)); return "grasp missed: the gripper closed on nothing, red is not on blue"
    go(A,ik(x,y,.06,g)); go(A,ik(x,y,.115,g))
    pb=-math.atan2(blue[1],blue[0])
    g2=min((v for v in (wrap(blue[2]+pb,math.pi/2)+i*math.pi/2 for i in (-1,0,1)) if abs(v)<1.46),key=lambda v:abs(v-g))
    bx,by=blue[0],blue[1]
    k.note("carrying it over the blue block")
    go(A,ik(bx,by,.115,g2),1)
    w=k.observe()["gripper_measured"]; print("holding",w)
    if w<-.030: return "lost the red block on the way, it is not on blue"
    for z,fi in ((.075,1),(Z+S+.002,2)): go(A,ik(bx,by,z,g2),fi)
    print("tip",[round(v,4) for v in tip(meas(A))],"want",bx,by,Z+S+.002)
    k.note("letting go and backing off")
    grip(A,0.8,1.0)
    go(A,ik(bx,by,.085,g2)); go(A,ik(bx,by,.13,g2)); grip(A,1.0,.3)
    return None
def check(A,blue):
    A["k"].note("measuring the result")
    b=list(blue[:3]); st=new()
    for q in views([b+[0.0],b+[S]],7):
        go(A,q); see(A,st)
        if len(st["red"])>=4: break
    if len(st["red"])<3:
        scan(A,st,("red",))
        if not st["red"]: return None,"red not seen whole from anywhere"
        x,e=fit(st["red"])
        for q in views([x[:3]+[0.0]],3): go(A,q); see(A,st)
        if len(st["red"])<3: return None,"red seen whole in only %d views"%len(st["red"])
    x,e=fit(st["red"],S,True)
    d=math.hypot(x[0]-b[0],x[1]-b[1]); w=A["k"].observe()["gripper_measured"]
    s="red's underside at height %.3f (block side %.3f), %.3f from blue's centre, fit %.1f px over %d views, gripper opening %.3f (0 = open)"%(x[3],S,d,e,len(st["red"]),w)
    if e<3 and abs(x[3]-S)<.008 and d<.018 and w>-.006: return True,s
    if e<5 and abs(x[3])<.014: return False,s
    return None,s
def run(k1):
    A={"k":k1,"b":[0.0]*6,"n":0}; done,ev=None,"nothing measured"
    try:
        grip(A,1.0,.3)
        for a in range(3):
            k1.note("looking for the blocks")
            est,st=locate(A)
            if est is None: return {"task_done":done,"evidence":"did not see both blocks whole; before: "+ev}
            for c in est: print(c,[round(v,4) for v in est[c][0]],"rms %.2f"%est[c][1],len(st[c]))
            if max(est[c][1] for c in est)>4: return {"task_done":done,"evidence":"poor fit of the blocks, nothing touched; before: "+ev}
            why=pick_place(A,est["red"][0],est["blue"][0]); print("result",why,"steps",A["n"])
            if why:
                done,ev=False,why; grip(A,1.0)
            else:
                done,ev=None,"placed, not measured yet"
                done,ev=check(A,est["blue"][0]); print(done,ev,A["n"])
                if done is not False: break
            if (k1.observe().get("steps_left") or 0)<30: break
    except RuntimeError as e:
        return {"task_done":None,"evidence":"stopped: %s; before: %s"%(e,ev)}
    return {"task_done":done,"evidence":ev}

import math
# Lengths are in "model units" (block edge = 0.04). M = fitted arm + wrist-camera model.
S=0.04
M=(0.00174,0.16878,0.24748,1.3859,0.22879,0.00348,0.10558,-0.01337,0.10741,-0.58749,-0.00188,0.00126,446.11462)
DT=0.256   # wrist_flex axis to finger tips
GZ=0.012   # finger tip height when grasping a block on the table
C=math.cos;N=math.sin;PI=math.pi
J5=('shoulder_pan','shoulder_lift','elbow_flex','wrist_flex','gripper_roll')
RGB=('red','green','blue')
V=[(0,.2,-.05,-1.5,0),(0,.2,-.4,-1.2,0),(.25,.2,-.05,-1.5,0),(-.25,.2,-.05,-1.5,0)]
V2=[(.45,.2,-.1,-1.45,0),(-.45,.2,-.1,-1.45,0),(0,.3,0,-1.45,0),(0,.1,.2,-1.55,0)]
def frame(j):
    r0,h,L1,a1,L2,a2=M[:6]
    q0,q1,q2,q3,g=j
    t1=q1+a1;t2=q1+q2+a2;p=q1+q2+q3
    r=r0+L1*C(t1)+L2*C(t2);z=h+L1*N(t1)+L2*N(t2)
    d=(C(p),0.,N(p));u=(-N(p),0.,C(p));cg=C(g);sg=N(g)
    return (r,0.,z),d,(cg*u[0],sg,cg*u[2]),(-sg*u[0],cg,-sg*u[2])
def rot(q0,v):
    c=C(-q0);s=N(-q0)
    return (c*v[0]-s*v[1],s*v[0]+c*v[1],v[2])
def tip(j):
    w,d,U,L=frame(j)
    return rot(j[0],[w[i]+DT*d[i] for i in range(3)]),rot(j[0],U),rot(j[0],L)
def cam(j):
    cx,cy,cz,ct,cw,cr,f=M[6:]
    w,d,U,L=frame(j)
    pos=[w[i]+cx*d[i]+cy*L[i]+cz*U[i] for i in range(3)]
    F=[C(ct)*C(cw)*d[i]+C(ct)*N(cw)*L[i]+N(ct)*U[i] for i in range(3)]
    U1=[-N(ct)*C(cw)*d[i]-N(ct)*N(cw)*L[i]+C(ct)*U[i] for i in range(3)]
    R1=[F[1]*U1[2]-F[2]*U1[1],F[2]*U1[0]-F[0]*U1[2],F[0]*U1[1]-F[1]*U1[0]]
    R=[C(cr)*R1[i]+N(cr)*U1[i] for i in range(3)]
    U2=[-N(cr)*R1[i]+C(cr)*U1[i] for i in range(3)]
    return rot(j[0],pos),rot(j[0],F),rot(j[0],R),rot(j[0],U2),f
def proj(k,x,y,z):
    o,F,R,U,f=k
    a=x-o[0];b=y-o[1];c=z-o[2]
    q=max(.01,a*F[0]+b*F[1]+c*F[2])
    return 320+f*(a*R[0]+b*R[1]+c*R[2])/q,240-f*(a*U[0]+b*U[1]+c*U[2])/q
def ext(k,x,y,w,z0):
    a=S/2*C(w);b=S/2*N(w);X=[];Y=[]
    for e,g in ((a-b,b+a),(-a-b,-b+a),(-a+b,-b-a),(a+b,b-a)):
        for z in (z0,z0+S):
            t=proj(k,x+e,y+g,z);X.append(t[0]);Y.append(t[1])
    return min(X),max(X),min(Y),max(Y)
def solve(A,b):
    n=len(b);Q=[A[i][:]+[b[i]] for i in range(n)]
    for i in range(n):
        p=max(range(i,n),key=lambda k:abs(Q[k][i]));Q[i],Q[p]=Q[p],Q[i]
        for k in range(i+1,n):
            t=Q[k][i]/Q[i][i]
            for l in range(i,n+1):Q[k][l]-=t*Q[i][l]
    x=[0]*n
    for i in range(n-1,-1,-1):x[i]=(Q[i][n]-sum(Q[i][l]*x[l] for l in range(i+1,n)))/Q[i][i]
    return x
def fit(obs,z0=0.,freez=False):
    # block from the bounding box of its colour in several views: x, y, yaw, z of underside, rms pixels
    def res(P):
        o=[]
        for k,e in obs:
            m=ext(k,P[0],P[1],P[2],P[3]);o+=[m[i]-e[i] for i in range(4)]
        return o
    k,e=obs[0];u=((e[0]+e[1])/2-320)/k[4];v=(240-(e[2]+e[3])/2)/k[4]
    d=[k[1][i]+u*k[2][i]+v*k[3][i] for i in range(3)]
    t=(z0+S/2-k[0][2])/d[2]
    x0=k[0][0]+t*d[0];y0=k[0][1]+t*d[1];best=None
    fr=[0,1,2,3] if freez else [0,1,2]
    for w0 in (.1,.5,.9,1.3):
        P=[x0,y0,w0,z0];r=res(P);c=sum(a*a for a in r);lam=1e-2
        for _ in range(25):
            J=[]
            for i in fr:
                Q=P[:];Q[i]+=1e-5;J.append([(a-b)/1e-5 for a,b in zip(res(Q),r)])
            A=[[sum(a*b for a,b in zip(p,q)) for q in J] for p in J];g=[-sum(a*b for a,b in zip(p,r)) for p in J]
            for i in range(len(fr)):A[i][i]*=1+lam;A[i][i]+=1e-6
            s=solve(A,g);Q=P[:]
            for i,v in zip(fr,s):Q[i]+=v
            rr=res(Q);cc=sum(a*a for a in rr)
            if cc<c:
                stop=c-cc<1e-4;P,r,c=Q,rr,cc;lam=max(lam/5,1e-7)
                if stop:break
            else:
                lam*=8
                if lam>1e6:break
        if best is None or c<best[0]:best=(c,P)
    c,P=best
    return P[0],P[1],P[2]%(PI/2),P[3],math.sqrt(c/(4*len(obs)))
def robust(obs):
    # on the table if that explains the views, else at a free height; may drop one half-hidden view
    if not obs:return None
    b=fit(obs)
    if b[4]<2.2:return b
    c=[b]
    if len(obs)>1:c+=[fit(obs,z,True) for z in (S,2*S)]
    b=min(c,key=lambda a:a[4])
    if b[4]<2.2 or len(obs)<3:return b
    for i in range(len(obs)):
        o=obs[:i]+obs[i+1:];c+=[fit(o),fit(o,S,True)]
    return min(c,key=lambda a:a[4])
def joints(k1):
    j=k1.observe()['joints'];return [j[n] for n in J5]
def go(k1,q,tol=None,n=4):
    # the joints stop up to 0.05 rad short, so repeat with the error added until within tol
    cmd=list(q)
    for i in range(n if tol else 1):
        cc=[max(-1.,min(1.,cmd[0])),max(-1.,min(1.,cmd[1])),max(-1.4,min(1.4,cmd[2])),max(-1.6,min(1.6,cmd[3])),max(-1.5,min(1.5,cmd[4]))]
        r=k1.move_joints([cc[0],cc[1],cc[2],0,cc[3],cc[4]])
        if not r['ok']:
            print('move',{a:b for a,b in r.items() if a!='image'})
            if r.get('error') not in (None,'not_reached'):raise RuntimeError('move refused: '+str(r.get('error')))
        k1.wait(.4);m=joints(k1)
        if not tol:break
        e=[a-b for a,b in zip(q,m)]
        if max(abs(v) for v in e)<tol:break
        cmd=[a+b for a,b in zip(cc,e)]
    return m
def ik(x,y,z,g):
    # gripper pointing straight down with the finger tips at x, y, z
    r0,h,L1,a1,L2,a2=M[:6]
    q0=-math.atan2(y,x);r=math.hypot(x,y)-r0;zz=z+DT-h
    d=math.hypot(r,zz);d=min(d,L1+L2-1e-4)
    t1=math.atan2(zz,r)+math.acos((L1*L1+d*d-L2*L2)/(2*L1*d))
    t2=math.atan2(zz-L1*N(t1),r-L1*C(t1))
    q1=t1-a1;q2=t2-a2-q1
    return [q0,q1,q2,max(-1.6,-PI/2-q1-q2),g]
def box(k1,c):
    f=k1.find_color(c).get('blobs')
    if not f:return None
    a=f[0];return (a['left'],a['right']+1,a['top'],a['bottom']+1),a['pixels']
def look(k1,views,O):
    for v in views:
        m=go(k1,v);k=cam(m)
        for c in RGB:
            f=box(k1,c)
            if not f:continue
            (l,r,t,b),px=f
            if px<300 or l<=0 or r>=640 or t<=0 or b>=365:continue
            if b>229 and not(l>179 and r<393) and not r<130-(b-231)*.815-2 and not l>436+(b-231)*.68:continue
            O[c].append((k,(l,r,t,b)))
def locate(k1):
    O={c:[] for c in RGB};look(k1,V,O)
    for v in V2:
        if min(len(O[c]) for c in RGB)>=2:break
        look(k1,[v],O)
    B={c:robust(O[c]) for c in RGB}
    for c in RGB:print(c,len(O[c]),B[c] and [round(v,4) for v in B[c]])
    return B
def wrap(a): return (a+PI/4)%(PI/2)-PI/4
def grips(yaw,x,y,others):
    # gripper_roll that squares the fingers to the block, with the most room to the other blocks
    g0=wrap(yaw-math.atan2(y,x));o=[]
    for g in (g0,g0-PI/2,g0+PI/2):
        if abs(g)>1.45:continue
        L=tip(ik(x,y,.1,g))[2];d=9.
        for q in others:
            a=q[0]-x;b=q[1]-y
            s=max(-.1,min(.1,a*L[0]+b*L[1]))
            d=min(d,math.hypot(a-s*L[0],b-s*L[1]))
        o.append((min(d,.07)-.005*abs(g),g))
    return max(o)[1]
def held(k1): return -.028<k1.observe()['gripper_measured']<-.008
def pick(k1,b,others):
    x,y=b[0],b[1];g=grips(b[2],x,y,others)
    k1.set_gripper(1)
    go(k1,ik(x,y,.13,g),.03,2)
    go(k1,ik(x,y,.055,g),.012,3)
    go(k1,ik(x,y,GZ,g),.006,4)
    k1.set_gripper(0);k1.wait(.3)
    t=tip(joints(k1))
    go(k1,ik(x,y,.06,g));go(k1,ik(x,y,.14,g),.03,2)
    w=held(k1);print('picked' if w else 'missed',k1.observe()['gripper_measured'])
    return w,(x-t[0][0])*t[1][0]+(y-t[0][1])*t[1][1],t[0][2]
def place(k1,x,y,yaw,z,off):
    g=wrap(yaw-math.atan2(y,x));U=tip(ik(x,y,.1,g))[1];x-=off*U[0];y-=off*U[1]
    go(k1,ik(x,y,max(.14,z+.04),g),.02,3)
    if not held(k1):print('lost it on the way');k1.set_gripper(1);return
    go(k1,ik(x,y,z+.015,g),.008,4)
    m=go(k1,ik(x,y,z+.002,g),.005,4)
    print('placed at',[round(v,4) for v in tip(m)[0]],'wanted',round(x,4),round(y,4),round(z,4))
    k1.set_gripper(.7);k1.wait(.3)
    go(k1,ik(x,y,z+.02,g));go(k1,ik(x,y,z+.06,g));go(k1,ik(x,y,z+.1,g));k1.set_gripper(1)
def side(x,y,g,off,z):
    # pose beside the tower: the camera sees it at a slant, centred between the open fingers
    a,b,sx,sy=x,y,0.,0.
    for _ in range(8):
        q=ik(a,b,z,g);U=tip(q)[1];k=cam(q)
        d=(proj(k,x,y,.06)[0]-285)*.0005;sx+=d*k[2][0];sy+=d*k[2][1]
        a=x+off*U[0]+sx;b=y+off*U[1]+sy
    return ik(a,b,z,g)
def verify(k1,T):
    # T: x, y, yaw of the tower. Look from two sides; every colour must be where its level predicts.
    # The lower blocks are partly hidden by the ones above, so their boxes may be smaller, not larger.
    bad=[];O=[];n=0
    for g in (1.3,-1.3):
        k=cam(go(k1,side(T[0],T[1],g,.07,.17)))
        for lv,c in enumerate(('green','blue','red')):
            f=box(k1,c);e=ext(k,T[0],T[1],T[2],lv*S);h=7 if c=='red' else 20
            if not f:bad.append(c+' not seen');continue
            b,px=f;d=[round(b[i]-e[i],1) for i in range(4)];print(c,b,px,d)
            if c=='red':O.append((k,b))
            if px<600 or not -7<d[0]<h or not -h<d[1]<7 or abs(d[2])>7 or d[3]>7 or (c=='red' and d[3]<-9):
                bad.append(c+' off by '+str(d))
            else:n+=1
    r=fit(O,2*S,True) if len(O)==2 else None
    ev='red block underside at height %.2f blocks, %.2f blocks from the tower axis; %d of 6 colour boxes from two sides fit green/blue/red stacked'%((r[3]/S,math.hypot(r[0]-T[0],r[1]-T[1])/S,n) if r else (-1,-1,n))
    ok=k1.observe()['gripper_measured']>-.003
    if r and not bad and ok and r[4]<4 and abs(r[3]-2*S)<.01 and math.hypot(r[0]-T[0],r[1]-T[1])<.012:return True,ev+'; gripper open and away'
    return None,ev+'; '+'; '.join(bad)
def near(a,b,t): return math.hypot(a[0]-b[0],a[1]-b[1])<t
def work(k1):
    k1.set_gripper(1);why=''
    for turn in range(6):
        if k1.observe().get('steps_left',120)<34:why+=' (too few motion steps left to go on)';break
        k1.note('looking for the blocks');B=locate(k1);r,g,b=(B[c] for c in RGB)
        if r and r[4]<4 and r[3]>1.6*S:return verify(k1,r)
        if not r or not b or r[4]>4 or b[4]>4:why='a block is hidden or not standing flat';continue
        if b[3]>.7*S:
            if g and g[4]<2.2 and g[3]<.01 and not near(g,b,.025):return False,'blue is raised but not on green'
            k1.note('red onto blue')
            ok,off,z=pick(k1,r,[b])
            if not ok:why='red not grasped';continue
            place(k1,b[0],b[1],b[2],z+2*S,off)
            k1.note('checking the tower from two sides');v,ev=verify(k1,b)
            if v:return v,ev
            why=ev;continue
        if not g or g[4]>4:why='green is hidden or not standing flat';continue
        k1.note('blue onto green')
        ok,off,z=pick(k1,b,[r,g])
        if not ok:why='blue not grasped';continue
        place(k1,g[0],g[1],g[2],z+S,off)
    B=locate(k1);on=[c for c in ('red','blue') if B[c] and B[c][4]<2.2 and B[c][3]<.01]
    if on:return False,why+'; still on the table: '+', '.join(on)
    return None,why
def run(k1):
    try:v,ev=work(k1)
    except RuntimeError as e:v,ev=None,str(e)
    print(v,ev);return {'task_done':v,'evidence':ev}

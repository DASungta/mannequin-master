# mocap.blend -> motion.npz：incam 那套每帧的关节位置和相对静止姿势的旋转（Blender 坐标，相机在原点朝 +Y）
import bpy,numpy as np,sys
out=sys.argv[sys.argv.index('--')+1]; s=bpy.context.scene; d={}
for p in('red','white'):
    a=bpy.data.objects[p+'_incam_rig']; g=bpy.data.objects[p+'_global_rig']; names=[b.name for b in a.data.bones]
    rest={n:np.array(a.data.bones[n].matrix_local.to_3x3()) for n in names}
    G=[];P=[];U=[]
    for f in range(s.frame_start,s.frame_end+1):
        s.frame_set(f); W=np.array(a.matrix_world.to_3x3()); Wg=np.array(g.matrix_world.to_3x3())
        G.append([W@np.array(a.pose.bones[n].matrix.to_3x3())@rest[n].T for n in names])
        P.append([list(a.matrix_world@a.pose.bones[n].head) for n in names])
        r=lambda o,w:w@np.array(o.pose.bones['pelvis'].matrix.to_3x3())
        U.append(r(a,W)@r(g,Wg).T@np.array([0,0,1.]))   # 重力向上方向在 incam 里
    d.update({p+'_G':np.array(G),p+'_P':np.array(P),p+'_up':np.array(U),p+'_J':np.array([list(a.data.bones[n].head_local) for n in names])})
    u=np.array(U); k=np.linspace(0,len(u)-1,5).astype(int); print('CHK',p,'up@',(k+1).tolist(),u[k].round(2).tolist())
    P=np.array(P); ia,ib=names.index('left_ankle'),names.index('right_ankle')
    for f in range(len(P)*2//3,len(P),5): print('CHK',p,f+1,'pelvis',P[f,0].round(2).tolist(),'Lank',P[f,ia].round(2).tolist(),'Rank',P[f,ib].round(2).tolist())
d['names']=np.array(names); c=s.camera.data; d['lens']=c.lens
np.savez(out,**d); print('CHK lens',c.lens,c.shift_x,c.shift_y)

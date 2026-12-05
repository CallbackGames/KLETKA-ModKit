"""Write the original skinned training creature as portable, reimportable glTF source art."""
import json
import math
import struct
from pathlib import Path


def write_rig(path: Path, preset: str):
    """glTF units are metres, Y up. Each rigid segment is weighted to one articulated joint."""
    biped = preset == "Ground Stalker (Biped)"
    flying = preset == "Flying Hunter"
    crawler = preset == "Wall Crawler"
    height = 1.05 if biped else 0.6 if flying else 0.32 if crawler else 0.57
    nodes = [{"name": "Root"}]
    positions = [(0., 0., 0.)]
    vertices, normals, joints, indices, colors = [], [], [], [], []
    def segment(name, parent, pivot, center, size, tint):
        index = len(nodes)
        nodes.append({"name": name, "translation": pivot})
        nodes[parent].setdefault("children", []).append(index)
        p = tuple(a + b for a, b in zip(positions[parent], pivot))
        positions.append(p)
        for axis in range(3):
            u, v = (axis+1) % 3, (axis+2) % 3
            for sign in (-1, 1):
                start = len(vertices)
                normal = [0., 0., 0.]
                normal[axis] = sign
                for a, b in ((-1,-1),(1,-1),(1,1),(-1,1)):
                    q = [p[i] + center[i] for i in range(3)]
                    q[axis] += sign * size[axis]/2
                    q[u] += sign*a*size[u]/2
                    q[v] += b*size[v]/2
                    vertices.append(q)
                    normals.append(normal)
                    colors.append(tint)
                    joints.append((index,0,0,0))
                indices.extend(start+i for i in (0,1,2,0,2,3))
        return index
    shell, joint, eye = (.18,.36,.38,1.), (.08,.11,.14,1.), (1.,.51,.08,1.)
    length = .38 if biped else .76
    body = segment("Chest",0,(0,height,0),(0,0,0),(.38,.47 if biped else .24,length),shell)
    head = segment("Head",body,(0,.32 if biped else .1,length*.48),(0,.03,.09),(.29,.24,.28),shell)
    segment("Visor",head,(0,.07,.235),(0,0,0),(.25,.07,.025),eye)
    limbs = []
    for side in (-1,1):
        for end in (-1,1):
            wing = flying or (biped and end==1)
            x = side*(.23 if biped else .21)
            y = .14 if wing else -.07
            z = end*(.04 if biped else length*.32)
            limb_len = .49 if biped else .28 if crawler else .36
            if wing:
                center = (side*(.29 if flying else .035),-.06 if flying else -.22,0)
                size = (.61,.075,.3) if flying else (.12,.44,.13)
            else:
                center = (side*.055,-limb_len/2,0)
                size = (.145,limb_len,.17)
            upper = segment(("Left" if side<0 else "Right")+("Front" if end==1 else "Rear"),body,
                            (x,y,z),center,size,shell)
            if not wing:
                segment("Foot"+str(upper), upper,(side*.055,-limb_len,0),(0,-.045,.055),(.16,.10,.27),joint)
            limbs.append((upper,side,end,wing))
    buf=bytearray()
    accessors, views = [], []
    def accessor(rows, fmt, component, shape, bounds=False):
        while len(buf)%4: buf.append(0)
        offset=len(buf)
        for row in rows: buf.extend(struct.pack("<"+fmt,*row))
        views.append({"buffer":0,"byteOffset":offset,"byteLength":len(buf)-offset})
        acc={"bufferView":len(views)-1,"componentType":component,"count":len(rows),"type":shape}
        if bounds:
            acc.update(min=list(map(min,zip(*rows))),max=list(map(max,zip(*rows))))
        accessors.append(acc)
        return len(accessors)-1
    attrs = {"POSITION":accessor(vertices,"3f",5126,"VEC3",True),
             "NORMAL":accessor(normals,"3f",5126,"VEC3"),"COLOR_0":accessor(colors,"4f",5126,"VEC4"),
             "JOINTS_0":accessor(joints,"4H",5123,"VEC4"),
             "WEIGHTS_0":accessor([(1,0,0,0)]*len(joints),"4f",5126,"VEC4")}
    tris = accessor([(i,) for i in indices],"H",5123,"SCALAR")
    matrices = [(1,0,0,0,0,1,0,0,0,0,1,0,-x,-y,-z,1) for x,y,z in positions]
    inverse = accessor(matrices,"16f",5126,"MAT4")
    skin_nodes=list(range(len(nodes)))
    nodes.append({"name":"SKM_TrainingCreature","mesh":0,"skin":0})
    animations=[]
    for clip, duration in (("Idle",1.4),("Stride",.65),("Strike",.65),("Death",.65)):
        times=accessor([(duration*i/4,) for i in range(5)],"f",5126,"SCALAR",True)
        channels, samplers = [], []
        def track(bone, prop, values):
            samples=accessor(values,"4f" if prop=="rotation" else "3f",5126,"VEC4" if prop=="rotation" else "VEC3")
            channels.append({"sampler":len(samplers),"target":{"node":bone,"path":prop}})
            samplers.append({"input":times,"output":samples,"interpolation":"LINEAR"})
        def rotate(bone, axis, degrees):
            values=[]
            for deg in degrees:
                ang=math.radians(deg)/2
                q=[0.,0.,0.,math.cos(ang)]
                q[axis]=math.sin(ang)
                values.append(q)
            track(bone,"rotation",values)
        if clip=="Death":
            track(body,"translation",[(0,height*(1-i*.19),0) for i in range(5)])
            rotate(body,2,[0,20,48,72,83])
        elif clip=="Strike":
            track(body,"translation",[(0,height,z) for z in (0,-.15,.28,.12,0)])
            rotate(head,0,[0,-22,27,9,0])
        else:
            amount=.075 if clip=="Stride" or flying else .018
            track(body,"translation",[(0,height+b*amount,0) for b in (0,1,0,-1,0)])
            for bone,side,end,wing in limbs:
                amplitude=(32 if clip=="Stride" or flying else 4)*side*end
                rotate(bone,2 if flying else 0,[0,amplitude,0,-amplitude,0])
        animations.append({"name":clip,"channels":channels,"samplers":samplers})
    doc={"asset":{"version":"2.0","generator":"KLETKA ModKit"},"scene":0,"scenes":[{"nodes":[0,len(nodes)-1]}],
         "nodes":nodes,"skins":[{"skeleton":0,"joints":skin_nodes,"inverseBindMatrices":inverse}],
         "meshes":[{"name":"SKM_TrainingCreature","primitives":[{"attributes":attrs,"indices":tris,"material":0}]}],
         "materials":[{"name":"TrainingShell","pbrMetallicRoughness":{"metallicFactor":0,"roughnessFactor":.85}}],
         "animations":animations,"buffers":[{"byteLength":len(buf)}],"bufferViews":views,"accessors":accessors}
    data=json.dumps(doc,separators=(",",":")).encode()
    data+=b" "*((-len(data))%4)
    buf.extend(bytes((-len(buf))%4))
    with path.open("xb") as file:
        file.write(struct.pack("<4sII",b"glTF",2,28+len(data)+len(buf)))
        file.write(struct.pack("<I4s",len(data),b"JSON")+data)
        file.write(struct.pack("<I4s",len(buf),b"BIN\0")+buf)


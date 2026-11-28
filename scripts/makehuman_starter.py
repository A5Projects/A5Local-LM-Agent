"""Offline curator utility for the HM08 business starter, not callable by model tools.

Run in portable Blender with --python this-file -- DOWNLOAD_DIR OUTPUT.glb.
Only known OBJ geometry, MHCLO vertex maps and PNGs are read from the packs.
"""
import sys
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


def obj(text, group=None):
    xyz, uv, faces = [], [], []
    current = ''
    for line in text.splitlines():
        s = line.split()
        if not s:
            continue
        if s[0] == 'v':
            xyz.append(list(map(float, s[1:4])))
        elif s[0] == 'vt':
            uv.append(tuple(map(float, s[1:3])))
        elif s[0] == 'g':
            current = s[1]
        elif s[0] == 'f' and (not group or current == group):
            faces.append([tuple(int(i)-1 for i in token.split('/')[:2]) for token in s[1:]])
    return np.array(xyz), uv, faces


def components(faces, index=0):
    parents = {}
    def root(i):
        parents.setdefault(i, i)
        while i != parents[i]:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i
    for face in faces:
        for pair in face:
            parents[root(pair[index])] = root(face[0][index])
    groups = {}
    for f in faces:
        groups.setdefault(root(f[0][index]), []).append(f)
    return sorted(groups.values(), key=len, reverse=True)


def fitted(archive, directory):
    name = next(n for n in archive.namelist() if n.startswith(directory+'/') and n.endswith('.mhclo'))
    text = archive.read(name).decode().splitlines()
    options = dict((s[0], s[1:]) for line in text if (s := line.split()) and s[0] in
                   ('x_scale','y_scale','z_scale','obj_file'))
    _, uv, faces = obj(archive.read(directory+'/'+options['obj_file'][0]).decode())
    scale = np.ones(3)
    for axis, key in enumerate(('x_scale','y_scale','z_scale')):
        if key in options:
            a,b,d = options[key]
            scale[axis] = abs(base[int(a),axis]-base[int(b),axis])/float(d)
    points = []
    pos = next(i for i,s in enumerate(text) if s.strip().startswith('verts ')) + 1
    for line in text[pos:]:
        s = line.split()
        if not s or s[0].startswith('#'):
            continue
        if not s[0].isdigit():
            break
        if len(s) == 1:
            points.append(base[int(s[0])])
        else:
            indices = list(map(int,s[:3]))
            weights = np.array(list(map(float,s[3:6])))
            points.append(weights @ base[indices] + scale * np.array(list(map(float,s[6:9]))))
    return np.asarray(points), uv, faces


def material(name, color, archive=None, image=None, alpha=False):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    shader = nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = mat.diffuse_color
    shader.inputs['Roughness'].default_value = .73
    if image:
        path = Path(tmp)/Path(image).name
        path.write_bytes(archive.read(image))
        tex = nodes.new('ShaderNodeTexImage')
        tex.image = bpy.data.images.load(str(path))
        links.new(tex.outputs['Color'], shader.inputs['Base Color'])
        if alpha:
            links.new(tex.outputs['Alpha'], shader.inputs['Alpha'])
        tex.image.pack()
    return mat


def mesh(name, xyz, uv, faces, mat):
    ids = sorted({i for face in faces for i,t in face})
    remap = {i:j for j,i in enumerate(ids)}
    data = bpy.data.meshes.new(name)
    data.from_pydata([(x*.1,-z*.1,(y-floor)*.1) for x,y,z in xyz[ids]], [],
                     [[remap[i] for i,t in face] for face in faces])
    data.update()
    layer = data.uv_layers.new(name='UVMap')
    flat = np.asarray([uv[t] for face in faces for i,t in face], dtype=np.float32)
    layer.data.foreach_set('uv', flat.ravel())
    data.polygons.foreach_set('use_smooth', np.ones(len(faces), dtype=bool))
    ob = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(ob)
    data.materials.append(mat)
    return ob


def load_inputs(folder):
    global base, floor
    base, uv, faces = obj((folder/'mh-base.obj').read_text(), 'body')
    for filename in ('mh-male.target','mh-build.target'):
        for line in (folder/filename).read_text().splitlines():
            s = line.split()
            if s and s[0].isdigit():
                base[int(s[0])] += list(map(float,s[1:4]))
    body_ids = list({i for f in faces for i,t in f})
    floor = min(base[body_ids,1])
    return uv, faces


def bounds(xyz, faces):
    points = xyz[list({i for f in faces for i,t in f})]
    return points.min(axis=0).round(2), points.max(axis=0).round(2)


if __name__ == '__main__':
    folder, output = map(Path, sys.argv[sys.argv.index('--')+1:][:2])
    body_uv, body_faces = load_inputs(folder)
    with ZipFile(folder/'mh-system.zip') as system, ZipFile(folder/'mh-suits-primary.zip') as suits, ZipFile(folder/'mh-materials.zip') as fabrics, TemporaryDirectory() as tmp:
        casual = fitted(system,'clothes/male_casualsuit01')
        formal = fitted(suits,'clothes/toigo_male_suit_tie_and_jacket')
        bpy.ops.wm.read_factory_settings(use_empty=True)
        mask = set()
        for item in ('clothes/male_casualsuit01','clothes/shoes01'):
            data = system.read(f'{item}/{Path(item).name}.mhclo').decode().split('delete_verts')[-1]
            for start,end in re.findall(r'(\d+)(?:\s*-\s*(\d+))?',data):
                mask.update(range(int(start),int(end or start)+1))
        skin = material('Skin',(.52,.3,.2),system,'skins/young_caucasian_male/young_lightskinned_male_diffuse.png')
        mesh('Body',base,body_uv,[f for f in body_faces if not all(i in mask for i,t in f)],skin)
        for name,folder_name,img,alpha in (
            ('Eyes','eyes/low-poly','eyes/materials/brown_eye.png',False),
            ('Hair','hair/short02','hair/short02/short02_diffuse.png',True),
            ('Brows','eyebrows/eyebrow001','eyebrows/eyebrow001/eyebrow001.png',True),
        ):
            mesh(name,*fitted(system,folder_name),material(name,(.08,.04,.02),system,img,alpha))
        mesh('Shoes',*fitted(system,'clothes/shoes01'),material('Leather',(.026,.019,.016)))
        xyz, uv, faces = casual
        shirt_faces, pants_faces = [], []
        for island in components(faces,index=1):
            (pants_faces if bounds(xyz,island)[0][1] < -5 else shirt_faces).extend(island)
        shirt_tex = next(n for n in fabrics.namelist() if n.endswith('whiteShirt.png'))
        shirt = mesh('Shirt',xyz,uv,shirt_faces,material('White cotton',(.85,.85,.85),fabrics,shirt_tex))
        # Close the casual shirt's open neck beneath the formal knot. Use the actual
        # chest profile so the inset stays behind the existing collar points.
        chest = BVHTree.FromPolygons(base, [[i for i,t in f] for f in body_faces])
        inset, quads = [], []
        for row in range(13):
            y = 5.85 + row*.074
            for col in range(13):
                x = (col-6)*.094
                hit = chest.ray_cast((x,y,5),(0,0,-1))[0]
                inset.append((x,y,hit.z+.036))
                i = len(inset)-1
                if row and col:
                    quads.append([(k,0) for k in (i-14,i-13,i,i-1)])
        bib = mesh('Collar inset',np.array(inset),[(0,0)],quads,material('Cotton collar inset',(.77,.78,.79)))
        bpy.ops.object.select_all(action='DESELECT')
        bib.select_set(True)
        shirt.select_set(True)
        bpy.context.view_layer.objects.active = shirt
        bpy.ops.object.join()
        mesh('Trousers',xyz,uv,pants_faces,material('Black twill',(.014,.016,.02)))
        # Refit the two genuine Suits 01 tie pieces to the shirt instead of the jacket insert.
        fabric = BVHTree.FromPolygons(xyz, [[i for i,t in f] for f in shirt_faces])
        points,tie_uv,formal_faces = formal
        blade,knot = (components(formal_faces)[n] for n in (2,4))
        assert (len(blade),len(knot)) == (678,382)
        for piece,is_blade in ((blade,True),(knot,False)):
            ids = sorted({i for f in piece for i,t in f})
            pts = points[ids].copy()
            if is_blade:
                pts[:,1] = 6.25 + 1.45*(pts[:,1]-6.25)
                edge = pts[:,1].min()
                pts[:,1] -= .26*np.clip(1-(pts[:,1]-edge)/.45,0,1)*np.clip(1-abs(pts[:,0])/.28,0,1)
            for j,(x,y,z) in enumerate(pts):
                hit = fabric.ray_cast((x,y,5),(0,0,-1))[0]
                if hit:
                    pts[j,2] = max(z, hit.z + (.075 if is_blade else .15)) + .035*(1-abs(x)/.35)
            points[ids] = pts
        mesh('Tie',points,tie_uv,blade+knot,material('Woven tie',(.028,.055,.12)))
        output.parent.mkdir(parents=True,exist_ok=True)
        bpy.ops.export_scene.gltf(filepath=str(output.resolve()),export_format='GLB',export_cameras=False)

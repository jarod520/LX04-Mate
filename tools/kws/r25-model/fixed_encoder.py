"""Offline specialization for the pinned 176-frame verifier only, never a general optimizer."""
import argparse
from hashlib import sha256
from pathlib import Path
import numpy as np
import onnx
import onnxruntime as ort

SOURCE='26a6e66120bad2b88e0c02f3418c97c30ad75abef16a32287f2acb8a8831ba83'


def session(model):
    opt=ort.SessionOptions()
    opt.intra_op_num_threads=1
    opt.graph_optimization_level=ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    return ort.InferenceSession(model.SerializeToString(),opt,providers=['CPUExecutionProvider'])


def inputs(x):
    return {'x':x,'x_lens':np.array([176],np.int64)}


def specialize(raw):
    if sha256(raw).hexdigest()!=SOURCE:
        raise ValueError('unexpected encoder')
    m=onnx.load_model_from_string(raw)
    g=m.graph
    for value,shape in zip([*g.input,*g.output],[[1,176,80],[1],[1,42,128],[1]]):
        for k,n in zip(value.type.tensor_type.shape.dim,shape):
            k.dim_value=n
    shapes=[n for n in g.node if n.op_type=='Shape']
    if len(shapes)!=260 or any(n.attribute for n in shapes):
        raise ValueError('unexpected shape operators')
    for node in shapes:
        g.output.append(onnx.helper.make_tensor_value_info(node.output[0],onnx.TensorProto.INT64,[None]))
    probe=session(m)
    zero=inputs(np.zeros((1,176,80),'f'))
    values=probe.run(None,zero)[2:]
    for scale in (1,9):
        sample=inputs(np.random.default_rng(scale).normal(size=(1,176,80)).astype('f')*scale)
        for a,b in zip(values,probe.run(None,sample)[2:]):
            if not np.array_equal(a,b):
                raise ValueError('variable shape')
    del g.output[2:]
    for n,v in zip(shapes,values):
        g.initializer.append(onnx.numpy_helper.from_array(v,n.output[0]))
        g.node.remove(n)
    # Keep the original arithmetic for all descendants of either input.
    dynamic={'x','x_lens'}
    # Compute all floating-point expressions on the target CPU. PC-folded
    # position features can differ on ARM even with identical model bytes.
    dynamic.update(v.name for v in g.initializer if v.data_type!=onnx.TensorProto.INT64)
    keep=[]
    for node in g.node:
        fp_const=node.op_type=='Constant' and any(
            a.t.data_type!=onnx.TensorProto.INT64 for a in node.attribute)
        if fp_const or dynamic.intersection(node.input):
            dynamic.update(node.output)
            keep.append(node)
    used={i for n in keep for i in n.input}|{o.name for o in g.output}
    frozen=[k for n in g.node for k in n.output if k in used and k not in dynamic]
    for name in frozen:
        g.output.append(onnx.ValueInfoProto(name=name))
    vals=session(m).run(frozen,zero)
    del g.output[2:]
    del g.node[:]
    g.node.extend(keep)
    old=[v for v in g.initializer if v.name in used]
    del g.initializer[:]
    g.initializer.extend(old)
    for name,v in zip(frozen,vals):
        g.initializer.append(onnx.numpy_helper.from_array(v,name))
    del g.value_info[:]
    onnx.checker.check_model(m)
    baseline=session(onnx.load_model_from_string(raw))
    candidate=session(m)
    rng=np.random.default_rng(86)
    for i in range(32):
        data=inputs(rng.normal(0,i%12,(1,176,80)).astype('f'))
        for a,b in zip(baseline.run(None,data),candidate.run(None,data)):
            if (a.shape!=b.shape or a.dtype!=b.dtype or not np.isfinite(b).all()
                    or a.tobytes()!=b.tobytes()):
                raise ValueError('parity failed')
    return m.SerializeToString()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    result=specialize(args.source.read_bytes())
    with args.out.open('xb') as f:
        f.write(result)
    print('exact 32',sha256(result).hexdigest())

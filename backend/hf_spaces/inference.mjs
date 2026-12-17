import * as ort from './ort.mjs'
import {Tokenizer} from './tokenizers.mjs'
ort.env.wasm.numThreads = 1
const i64 = ids => new ort.Tensor('int64',BigInt64Array.from(ids,BigInt),[1,ids.length])
export async function load(kind, read) {
  const json = async file => JSON.parse(new TextDecoder().decode(await read(file)))
  const tok = new Tokenizer(await json('tokenizer.json'),await json('tokenizer_config.json'))
  const session = async file => ort.InferenceSession.create(await read(file),{executionProviders:['wasm']})
  if(kind==='grader'){
    const model = await session('model.onnx')
    async function embed(text){
      if(!text.trim()) throw Error('Enter both answers.')
      const {ids} = tok.encode(text)
      if(ids.length>256) throw Error('Shorten each answer to 256 tokens or fewer.')
      const {last_hidden_state:h} = await model.run({input_ids:i64(ids),attention_mask:i64(ids.map(()=>1)),token_type_ids:i64(ids.map(()=>0))})
      const vector = new Float64Array(h.dims[2])
      h.data.forEach((v,i)=>vector[i%vector.length]+=v)
      const norm = Math.hypot(...vector)
      return vector.map(v=>v/norm)
    }
    return async (answer,reference,max)=>{
      const a=await embed(answer), b=await embed(reference)
      const score=Math.min(1,Math.max(0,a.reduce((s,v,i)=>s+v*b[i],0)))
      return (score*max).toFixed(2)+' / '+max+' points · '+(100*score).toFixed(1)+'% similarity'
    }
  }
  const encoder=await session('encoder_model.onnx')
  const decoder=await session('decoder_model.onnx')
  return async pixels=>{
    const {last_hidden_state:hidden}=await encoder.run({pixel_values:new ort.Tensor('float32',pixels,[1,3,384,384])})
    const ids=[2]
    while(ids.length<65){
      const {logits}=await decoder.run({input_ids:i64(ids),encoder_hidden_states:hidden})
      const row=logits.data.subarray(-logits.dims[2])
      let best=0
      for(let j=1;j<row.length;j++) if(row[j]>row[best]) best=j
      logits.dispose()
      if(best===2) break
      ids.push(best)
    }
    hidden.dispose()
    return tok.decode(ids.slice(1),{skip_special_tokens:true}).trim() || 'No text detected.'
  }
}

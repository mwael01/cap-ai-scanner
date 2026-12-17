// Shared by the React dashboard and the offline Pi. Build the Pi copy with npm run editor.
export function mountPaperEditor(host: HTMLElement) {
  host.innerHTML = `
    <style>
      .paper-builder { display:grid; gap:14px; padding:16px 0; font: 14px/1.5 system-ui,sans-serif; }
      .paper-builder label { display:grid; gap:5px; font-size:13px; font-weight:600; min-width:0; }
      .paper-builder input,.paper-builder select,.paper-builder textarea {
        color:#172338; background:white; padding:9px; font:400 14px system-ui; width:100%;
        border:1px solid #c8d2e0; border-radius:8px; min-width:0;
      }
      .paper-builder button { border:1px solid #c8d2e0; border-radius:8px; background:white;
        color:#3730a3; padding:8px 12px; cursor:pointer; font-weight:600; }
      .paper-builder button:hover { background:#eef2ff; }
      .paper-builder .fields { display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(min(100%,165px),1fr)); }
      .paper-builder fieldset { display:grid; min-width:0; margin:12px 0; padding:14px;
        gap:10px; background:#f7f9fc; border:1px solid #dce3ee; border-radius:12px; }
      .paper-builder .options { display:flex; flex-wrap:wrap; gap:8px; }
      .paper-builder summary { cursor:pointer; font-weight:600; }
      .paper-builder [hidden] {display:none!important}
    </style>
    <div class="paper-builder">
      <label>Exam title<input name="title" maxlength="120" required></label>
      <details>
        <summary>Paper details</summary>
        <div class="fields">
          <label>Printed subject<input name="subject" maxlength="80"></label>
          <label>Class<input name="class_name" maxlength="80"></label>
          <label>Printed date<input name="date" maxlength="40"></label>
        </div>
        <label>Instructions<textarea name="instructions" maxlength="200"></textarea></label>
      </details>
      <div>
        <strong>Objective questions</strong>
        <div data-list="objective"></div>
        <div class="options">
          <button type="button" data-kind="mcq">+ Multiple choice</button>
          <button type="button" data-kind="true_false">+ True or false</button>
        </div>
      </div>
      <div>
        <strong>Written questions</strong>
        <div data-list="written"></div>
        <div class="options">
          <button type="button" data-kind="short_answer">+ Short answer</button>
          <button type="button" data-kind="essay">+ Essay</button>
        </div>
      </div>
      <details>
        <summary>Advanced · Import or edit JSON</summary>
        <input aria-label="Import paper definition" type="file" accept=".json,application/json">
        <textarea aria-label="Paper definition" rows="9" spellcheck="false"></textarea>
        <button type="button" data-apply>Apply to form</button>
        <span role="alert"></span>
      </details>
    </div>`;
  const raw = host.querySelector<HTMLTextAreaElement>('[aria-label="Paper definition"]')!;
  const file = host.querySelector<HTMLInputElement>('[type=file]')!;
  const feedback = host.querySelector<HTMLElement>('[role=alert]')!;
  const kinds = {mcq:'Multiple choice',true_false:'True or false',short_answer:'Short answer',essay:'Essay'};
  type Kind = keyof typeof kinds;
  type Question = {kind?:Kind;prompt?:string;points?:number;choices?:string[];answer?:string};
  type Paper = {questions:Question[];written_questions?:Question[];[key:string]:unknown};
  let base: Paper = {questions:[]};
  const get = (name:string, parent:Element=host) =>
    parent.querySelector<HTMLInputElement>(`[name="${name}"]`)!;
  const list = (written:boolean) =>
    host.querySelector<HTMLElement>(written?'[data-list=written]':'[data-list=objective]')!;
  const meta = ['title','subject','class_name','date','instructions'];
  const labels = new WeakMap<Element,string[]>();
  function add(q:Question) {
    const kind = q.kind ?? 'mcq';
    const written = kind==='short_answer'||kind==='essay';
    const group = list(written);
    const row = document.createElement('fieldset');
    row.dataset.type=kind;
    row.innerHTML=`
      <legend></legend>
      <label>Question<input name="prompt" required maxlength="240"></label>
      <div class="fields" data-choices></div>
      <div class="fields">
        <label>Points<input type="number" name="points" min="0.01" max="100" step="any" required></label>
        <label>Correct answer<select name="answer" required></select></label>
      </div>
      <div class="options"><button type="button">Remove question</button></div>`;
    row.querySelector('legend')!.textContent=kinds[kind];
    get('prompt',row).value=q.prompt??'';
    get('points',row).value=String(q.points??(written?4:1));
    const select=row.querySelector('select')!;
    if (written) select.parentElement!.remove();
    else {
      const choices=kind==='mcq'?'ABCD':'TF';
      const tf=q.choices?.length?q.choices:['True','False'];
      if(kind==='true_false') labels.set(row,tf);
      select.add(new Option('Choose answer',''));
      [...choices].forEach((letter,i)=>{
        if(kind==='mcq'){
          const label=document.createElement('label');
          label.textContent='Choice '+letter;
          const input=document.createElement('input');
          input.required=true;
          input.maxLength=160;
          input.value=q.choices?.[i]??'';
          label.append(input);
          row.querySelector('[data-choices]')!.append(label);
        }
        select.add(new Option(kind==='mcq'?letter:tf[i],letter));
      });
      select.value=q.answer??'';
    }
    row.querySelector('button')!.onclick=()=>{ row.remove(); sync(); };
    group.append(row);
  }
  function collect(written:boolean) {
    return Array.from(list(written).querySelectorAll('fieldset'),row=>{
      const kind=row.dataset.type as Kind;
      const q: Question={kind,prompt:get('prompt',row).value,points:Number(get('points',row).value)};
      if(!written){
        q.answer=get('answer',row).value;
        q.choices=labels.get(row)??Array.from(row.querySelectorAll<HTMLInputElement>('[data-choices] input'),el=>el.value);
      }
      return q;
    });
  }
  function value(){
    const paper:Paper={...base,questions:collect(false),written_questions:collect(true)};
    for(const key of meta) {
      if(get(key).value || key in base || key==='title') paper[key]=get(key).value;
    }
    return paper;
  }
  let pending=false;
  function sync(){
    if(!pending) raw.value=JSON.stringify(value(),null,2);
  }
  function apply(){
    const paper:Paper=JSON.parse(raw.value);
    const written=paper.written_questions??[];
    if(!Array.isArray(paper.questions)|| !Array.isArray(written) ||
       paper.questions.length>100 || written.length>12 ||
       paper.questions.some(q=>!q || !['mcq','true_false'].includes(q.kind??'mcq') ||
         (q.choices!=null && !Array.isArray(q.choices))) ||
       written.some(q=>!q || !['short_answer','essay'].includes(q.kind??'short_answer')))
      throw Error('Check the question types and counts in the imported paper.');
    base=paper;
    for(const key of meta) get(key).value=String(paper[key]??'');
    list(false).replaceChildren();
    list(true).replaceChildren();
    paper.questions.forEach(add);
    written.forEach(q=>add({...q,kind:q.kind??'short_answer'}));
    pending=false;
    feedback.textContent='Loaded. Review the questions before saving.';
    sync();
  }
  function importText(){
    try {apply();} catch(err){ feedback.textContent=String(err); }
  }
  host.querySelector<HTMLButtonElement>('[data-apply]')!.onclick=importText;
  file.onchange=async()=>{
    const chosen=file.files?.[0];
    if(!chosen)return;
    if(chosen.size>1048576){feedback.textContent='Choose a file under 1 MB.';return;}
    raw.value=await chosen.text();
    pending=true;
    importText();
  };
  host.querySelectorAll<HTMLButtonElement>('[data-kind]').forEach(button=>{
    button.onclick=()=>{
      add({kind:button.dataset.kind as Kind});
      sync();
    };
  });
  host.oninput=(event)=>{
    if(event.target===raw) {pending=true;feedback.textContent='Apply changes to update the form.';}
    else sync();
  };
  sync();
  return ()=>{
    if(pending) throw Error('Apply your JSON changes before saving.');
    if(!list(false).children.length) throw Error('Add at least one objective question.');
    for(const field of host.querySelectorAll<HTMLInputElement>('input[required], select[required]')) {
      if(!field.reportValidity()||!field.value.trim()) throw Error('Complete the required fields before saving.');
    }
    return value();
  };
}

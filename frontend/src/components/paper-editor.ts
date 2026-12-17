// Shared by the React dashboard and the offline Pi. Build the Pi copy with npm run editor.
export function mountPaperEditor(host: HTMLElement) {
  host.innerHTML = `
    <style>
      .paper-builder { display:grid; grid-template-columns:minmax(0,1fr); gap:18px; padding:16px 0; color:#172338; font: 14px/1.5 system-ui,sans-serif; }
      .paper-builder * { box-sizing:border-box; }
      .paper-builder .builder-summary { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; padding:12px 16px; background:#e9f5f1; color:#095b4a; border-radius:12px; }
      .paper-builder .builder-summary strong { font-size:16px; }
      .paper-builder .section-title { font-size:17px; margin-bottom:5px; display:block; }
      .paper-builder small,.paper-builder p { margin:2px 0 8px; color:#475569; font-size:13px; }
      .paper-builder legend { padding:2px 8px; font-size:14px; font-weight:700; color:#30436f; }
      .paper-builder .rule { display:grid; grid-template-columns:minmax(0,1fr) 78px auto; align-items:end; gap:8px; margin:10px 0; }
      .paper-builder .rubric { background:white; border:1px solid #dce3ee; border-radius:10px; padding:12px; }
      .paper-builder .options [data-remove] { color:#9f3434; margin-left:auto; }
      .paper-builder :is(input,textarea,select,button):focus-visible { outline:3px solid #93c5fd; outline-offset:1px; }
      .paper-builder textarea { resize:vertical; }
      @media(max-width:550px){ .paper-builder .rule { grid-template-columns:1fr 72px; } .paper-builder .rule label:first-child {grid-column:1/-1} }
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
      <div class="builder-summary"><strong>Exam builder</strong><span data-count aria-live="polite"></span></div>
      <div class="fields">
      <label>Exam title<input name="title" maxlength="120" placeholder="e.g. Biology midterm" required></label>
      <div>
        <label>Total grade<input name="total_grade" type="number" step="0.01" min="0.01" max="11200"></label>
        <small data-total aria-live="polite"></small>
      </div>
      </div>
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
        <strong class="section-title">Objective questions</strong>
        <p>Start with at least one multiple-choice or true-or-false question.</p>
        <div data-list="objective"></div>
        <div class="options">
          <button type="button" data-kind="mcq">+ Multiple choice</button>
          <button type="button" data-kind="true_false">+ True or false</button>
        </div>
      </div>
      <div>
        <strong class="section-title">Written questions</strong>
        <p>Automatic grading is on. Model answers and grading criteria stay off the printed paper.</p>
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
  type Criterion = {description:string;weight:number};
  type Question = {kind?:Kind;prompt?:string;points?:number;choices?:string[];answer?:string;model_answer?:string;criteria?:Criterion[]};
  type Paper = {questions:Question[];written_questions?:Question[];[key:string]:unknown};
  let base: Paper = {questions:[]};
  const get = (name:string, parent:Element=host) =>
    parent.querySelector<HTMLInputElement>(`[name="${name}"]`)!;
  const list = (written:boolean) =>
    host.querySelector<HTMLElement>(written?'[data-list=written]':'[data-list=objective]')!;
  const meta = ['title','subject','class_name','date','instructions'];
  const labels = new WeakMap<Element,string[]>();
  function gradingCriteria(row:HTMLElement,criteria:Criterion[]){
    const box=document.createElement('div');
    box.className='rubric';
    box.innerHTML=`<strong>Grading criteria</strong>
      <p>Optional. With criteria, 50% comes from the model answer and 50% from the expected ideas below. Weight 2 counts twice as much as weight 1.</p>
      <div data-rules></div><button type="button">+ Add criterion</button>`;
    const rules=box.querySelector<HTMLElement>('[data-rules]')!;
    const button=box.querySelector('button')!;
    function insert(criterion:Criterion){
      if(rules.children.length>=10) return;
      const rule=document.createElement('div');
      rule.className='rule';
      rule.innerHTML=`<label>Expected idea<input name="description" maxlength="400" required placeholder="e.g. Water leaves the cell by osmosis"></label>
        <label>Weight<input name="weight" type="number" step="any" min="0.01" max="100" required></label>
        <button type="button" aria-label="Remove criterion">Remove</button>`;
      get('description',rule).value=criterion.description;
      get('weight',rule).value=String(criterion.weight);
      rule.querySelector('button')!.onclick=()=>{rule.remove();button.disabled=false;sync();};
      rules.append(rule);
      button.disabled=rules.children.length>=10;
    }
    criteria.forEach(insert);
    button.onclick=()=>{
      insert({description:'',weight:1});
      sync();
      rules.lastElementChild?.querySelector('input')?.focus();
    };
    row.querySelector('.options')!.before(box);
  }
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
      <div class="options"><button type="button" data-up>Move up</button>
        <button type="button" data-down>Move down</button>
        <button type="button" data-remove>Remove question</button></div>`;
    row.querySelector('legend')!.textContent=kinds[kind];
    get('prompt',row).value=q.prompt??'';
    get('points',row).value=String(q.points??(written?4:1));
    const select=row.querySelector('select')!;
    if (written) {
      select.parentElement!.remove();
      const label=document.createElement('label');
      label.textContent='Model answer';
      const input=document.createElement('textarea');
      input.name='model_answer';
      input.required=true;
      input.maxLength=4000;
      input.rows=3;
      input.placeholder='Write a complete example of a full-credit response.';
      input.value=q.model_answer??'';
      label.append(input);
      row.querySelector('[data-choices]')!.append(label);
      gradingCriteria(row,q.criteria??[]);
    }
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
    row.querySelector<HTMLButtonElement>('[data-remove]')!.onclick=()=>{ row.remove(); sync(); };
    row.querySelector<HTMLButtonElement>('[data-up]')!.onclick=()=>{
      if(row.previousElementSibling) row.previousElementSibling.before(row);
      sync();
    };
    row.querySelector<HTMLButtonElement>('[data-down]')!.onclick=()=>{
      if(row.nextElementSibling) row.nextElementSibling.after(row);
      sync();
    };
    group.append(row);
  }
  function collect(written:boolean) {
    return Array.from(list(written).querySelectorAll('fieldset'),row=>{
      const kind=row.dataset.type as Kind;
      const q: Question={kind,prompt:get('prompt',row).value,points:Number(get('points',row).value)};
      if(written) {
        q.model_answer=get('model_answer',row).value.trim();
        const criteria=Array.from(row.querySelectorAll('.rule'),rule=>({
          description:get('description',rule).value.trim(),weight:Number(get('weight',rule).value)
        }));
        if(criteria.length) q.criteria=criteria;
      }
      else {
        q.answer=get('answer',row).value;
        q.choices=labels.get(row)??Array.from(row.querySelectorAll<HTMLInputElement>('[data-choices] input'),el=>el.value);
      }
      return q;
    });
  }
  function value(){
    const paper:Paper={...base,questions:collect(false),written_questions:collect(true)};
    delete paper.total_grade;
    if(get('total_grade').value) paper.total_grade=Number(get('total_grade').value);
    for(const key of meta) {
      if(get(key).value || key in base || key==='title') paper[key]=get(key).value;
    }
    return paper;
  }
  let pending=false;
  function sync(){
    const paper=value();
    const sum=[...paper.questions,...(paper.written_questions??[])].reduce((n,q)=>n+(q.points||0),0);
    const total=get('total_grade');
    total.placeholder=String(Number(sum.toFixed(2)));
    const rows=host.querySelectorAll('fieldset');
    host.querySelector<HTMLElement>('[data-count]')!.textContent=
      rows.length+' questions · '+(total.value||total.placeholder)+' points';
    rows.forEach((row,i)=>{
      row.querySelector('legend')!.textContent='Q'+(i+1)+' · '+kinds[row.dataset.type as Kind];
      row.querySelector<HTMLButtonElement>('[data-up]')!.hidden=!row.previousElementSibling;
      row.querySelector<HTMLButtonElement>('[data-down]')!.hidden=!row.nextElementSibling;
    });
    host.querySelector<HTMLElement>('[data-total]')!.textContent=total.value
      ? 'Question points will scale proportionally to '+total.value+' in total.'
      : 'Uses the sum of question points. Enter a different total to scale all questions proportionally.';
    if(!pending) raw.value=JSON.stringify(paper,null,2);
  }
  function apply(){
    const paper:Paper=JSON.parse(raw.value);
    const written=paper.written_questions??[];
    if(!Array.isArray(paper.questions)|| !Array.isArray(written) ||
       paper.questions.length>100 || written.length>12 ||
       paper.questions.some(q=>!q || !['mcq','true_false'].includes(q.kind??'mcq') ||
         (q.choices!=null && !Array.isArray(q.choices))) ||
       written.some(q=>!q || !['short_answer','essay'].includes(q.kind??'short_answer') ||
         (q.criteria!=null && (!Array.isArray(q.criteria)||q.criteria.length>10 ||
          q.criteria.some(c=>!c||typeof c.description!=='string'||!Number.isFinite(c.weight))))))
      throw Error('Check the question types and counts in the imported paper.');
    base=paper;
    get('total_grade').value=String(paper.total_grade??'');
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
      const group=list(button.dataset.kind==='essay'||button.dataset.kind==='short_answer');
      group.lastElementChild?.querySelector('input')?.focus();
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
    if(!get('total_grade').reportValidity()) throw Error('Enter a positive total grade with up to two decimals.');
    for(const field of host.querySelectorAll<HTMLInputElement>('input[required], select[required], textarea[required]')) {
      if(!field.reportValidity()||!field.value.trim()) throw Error(field.name==='model_answer'
        ? 'Enter a model answer for every written question.' : 'Complete the required fields before saving.');
    }
    return value();
  };
}

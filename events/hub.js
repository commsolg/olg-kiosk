'use strict';
(() => {
 const main=document.querySelector('main'), root=new URL(document.body.dataset.root,location.href), hub=new URL('events/',root), id=new URLSearchParams(location.search).get('event')||document.body.dataset.event;
 let lang=new URLSearchParams(location.search).get('lang')==='es'?'es':'en';
 const words={en:{heading:'Life in our parish',title:'Events & community',intro:'Explore parish events, find the details, and share an invitation.',search:'Search events',back:'All events',date:'Date',time:'Time',location:'Location',flyer:'Open full-size flyer',details:'View details',share:'Share event',copied:'Link copied',copy:'Copy this event link:',empty:'No matching events.',qrTitle:'QR code on the flyer',qr:'Scan the QR code on the flyer or use the link below.',qrUnavailable:'We could not verify a public link for this flyer’s QR code.',qrSignup:'The printed QR code opens the form editor. Use the public signup link below.',register:'Open registration form',missing:'Event not found'},es:{heading:'La vida en nuestra parroquia',title:'Eventos y comunidad',intro:'Explore los eventos parroquiales, consulte los detalles y comparta una invitación.',search:'Buscar eventos',back:'Todos los eventos',date:'Fecha',time:'Hora',location:'Lugar',flyer:'Abrir volante en tamaño completo',details:'Ver detalles',share:'Compartir evento',copied:'Enlace copiado',copy:'Copie este enlace:',empty:'No se encontraron eventos.',qrTitle:'Código QR del volante',qr:'Escanee el código QR del volante o use el enlace de abajo.',qrUnavailable:'No pudimos verificar un enlace público para el código QR de este volante.',qrSignup:'El código QR impreso abre el editor del formulario. Use el enlace público de inscripción de abajo.',register:'Abrir formulario de inscripción',missing:'Evento no encontrado'}};
 const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text)n.textContent=text;if(cls)n.className=cls;return n;};
 const link=(text,url,cls)=>{const a=el('a',text,cls);a.href=url;if(new URL(url,location.href).origin!==location.origin){a.target='_blank';a.rel='noopener noreferrer';}return a;};
 const local=(p)=>new URL(p,root).href;
 const eventUrl=(e)=>{const u=new URL(hub);u.searchParams.set('event',e.id);if(lang==='es')u.searchParams.set('lang','es');return u.href;};
 function image(e){const img=el('img');img.src=local(e.image);img.alt=e.title;img.loading='lazy';img.decoding='async';return img;}
 // Order: dated events by date (deadlines by their deadline, from "sortAt"), weekly events last.
 const sortKey=e=>e.recurring&&!e.endsAt?'9999':(e.sortAt||e.startsAt||e.endsAt||'9998');
 function render(){
  const t=words[lang];document.documentElement.lang=lang;document.querySelector('#language').textContent=lang==='en'?'Español':'English';main.replaceChildren();
  const hiddenEventIds=new Set(["sidewalk-ministry-christmas-lunch-2026","homebound-ministry-volunteers","sick-homebound-communion","immaculate-heart-prayer-group","cenaculos-prayer-group","stitching-4-outreach-sewing-ministry","sidewalk-rosary-distribution","parish-giving-envelope-transition","formed-parish-subscription","umbrella-fundraiser","acts-men-spanish-2027","acts-women-spanish-2027","acts-teen-retreat-2027","womens-acts-retreat","wyd-2027-delegation","seminarians-giving-tree"]);const all=(Array.isArray(window.OLG_EVENTS)?window.OLG_EVENTS:[]).filter(e=>!hiddenEventIds.has(e.id)).sort((a,b)=>sortKey(a).localeCompare(sortKey(b)));
  const copy=e=>lang==='es'?{...e,...(window.OLG_EVENT_ES||{})[e.id]}:e;
  if(!all.length){main.append(el('p',lang==='es'?'No se pudieron cargar los eventos. Intente actualizar la página.':'Events could not be loaded. Please refresh the page.'));return;}
  if(id){const raw=all.find(e=>e.id===id);main.append(link('← '+t.back,hub.href+(lang==='es'?'?lang=es':''),'back'));if(!raw){main.append(el('h1',t.missing));return;}
   const e=copy(raw);document.title=e.title+' | Our Lady of Guadalupe';const layout=el('div',null,'detail');const content=el('article');content.append(el('p',t.heading,'eyebrow'),el('h1',e.title));const dl=el('dl');for(const key of ['date','time','location'])if(e[key]){dl.append(el('dt',t[key]),el('dd',e[key]));}content.append(dl,el('p',e.description,'description'));
   if(e.flyerQr){
    const callout=el('section',null,'flyer-qr');
    const qr=e.flyerQr;
    callout.append(el('h2',t.qrTitle),el('p',qr.url ? (qr.responderLink ? t.qrSignup : t.qr) : t.qrUnavailable));
    if(qr.url)callout.append(link(lang==='es'?qr.labelEs:qr.label,qr.url,'button'));
    content.append(callout);
   }
   if(e.registrationUrl&&/^https?:\/\//.test(e.registrationUrl))content.append(link(t.register,e.registrationUrl,'button'));
   if(e.flyerLinks?.length){const links=el('div',null,'official-links');e.flyerLinks.forEach((url,i)=>{if(/^https:\/\//.test(url))links.append(link((lang==='es'?'Enlace del volante oficial':'Official flyer link')+(e.flyerLinks.length>1?' '+(i+1):'')+' ↗',url,'button'));});content.append(links);}
   if(e.links?.length){const group=el('div',null,'official-links');for(const item of e.links)if(/^https:\/\//.test(item.url)&&item.url!==e.flyerQr?.url)group.append(link((lang==='es'?item.labelEs:item.label)+' ↗',item.url,'button'));if(group.childElementCount)content.append(group);}
   if(e.links?.length)content.append(el('p',lang==='es'?'Los enlaces externos se abren en otra pestaña. Puede regresar a esta página.':'External links open in another tab. You can return to this page.'));
   const share=el('button',t.share,'button');share.type='button';share.onclick=async()=>{const url=eventUrl(raw);try{if(navigator.share)await navigator.share({title:e.title,url});else {await navigator.clipboard.writeText(url);share.textContent=t.copied;}}catch(err){if(err.name!=='AbortError')window.prompt(t.copy,url);}};content.append(share);
   const figure=el('figure');const a=link('',local(e.image));a.append(image(e));figure.append(a,link(t.flyer,local(e.image),'flyer-link'));layout.append(content,figure);main.append(layout);if(e.gallery?.length){const gallery=el('section',null,'gallery');for(const g of e.gallery){const f=el('figure');const caption=lang==='es'?g.captionEs:g.caption;const a=link('',local(g.image));const img=el('img');img.src=local(g.image);img.alt=caption;img.loading='lazy';a.append(img);f.append(el('figcaption',caption),a,link(t.flyer,local(g.image),'flyer-link'));gallery.append(f);}main.append(gallery);}return;
  }
  document.title=t.title+' | Our Lady of Guadalupe';main.append(el('p',t.heading,'eyebrow'),el('h1',t.title),el('p',t.intro,'intro'));
  const label=el('label',t.search);label.htmlFor='search';const search=el('input');search.id='search';search.type='search';search.placeholder=t.search;const count=el('p',null,'count');count.setAttribute('aria-live','polite');const grid=el('div',null,'grid');main.append(label,search,count,grid);
  function filter(){grid.replaceChildren();const query=search.value.toLocaleLowerCase(lang);const matches=all.map(copy).filter(e=>[e.title,e.date,e.location,e.description].join(' ').toLocaleLowerCase(lang).includes(query));count.textContent=matches.length?(lang==='es'?`${matches.length} eventos e información parroquial`:`${matches.length} events & parish notices`):t.empty;for(const e of matches){const card=link('',eventUrl(e),'card');card.append(image(e));const body=el('div',null,'card-body');body.append(el('p',e.date,'eyebrow'),el('h2',e.title),el('p',e.location),el('span',t.details+' →','action'));card.append(body);grid.append(card);}}
  search.addEventListener('input',filter);filter();
 }
 document.querySelector('#language').onclick=()=>{lang=lang==='en'?'es':'en';const url=new URL(location.href);url.searchParams.set('lang',lang);history.replaceState(null,'',url);render();};render();
})();

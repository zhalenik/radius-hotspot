for (const button of document.querySelectorAll('[data-copy]')) {
 button.onclick=async()=>{
  const text=button.previousElementSibling;
  try {
   await navigator.clipboard.writeText(text.textContent);
   button.textContent='Скопировано';
  }catch{
   const range=document.createRange();range.selectNodeContents(text);
   const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);
   button.textContent='Текст выделен';
  }
 };
}

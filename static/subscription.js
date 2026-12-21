for(const b of document.querySelectorAll('[data-buy]'))b.onclick=()=>document.getElementById(b.dataset.buy).showModal();
for(const b of document.querySelectorAll('[data-close]'))b.onclick=()=>b.closest('dialog').close();
const payment=document.querySelector('[data-open-payment]');
if(payment){
 payment.showModal();
 history.replaceState(null,'',location.pathname);
}

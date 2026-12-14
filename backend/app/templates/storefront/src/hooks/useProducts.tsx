import React, {createContext, useContext} from 'react';
import {Link, NavLink} from 'react-router-dom';
import {useCart} from './useCart';
import './store.css';

const shapes = [
  '<path d="M77 150V112a83 83 0 01166 0v38" fill="none" stroke="#242731" stroke-width="22"/><path d="M77 126v-14a83 83 0 01166 0v14" fill="none" stroke="#f9fafb" stroke-opacity=".5" stroke-width="6"/><g fill="url(#paint)" stroke="#252835" stroke-width="8"><rect x="54" y="110" width="61" height="94" rx="25" transform="rotate(-14 84 157)"/><rect x="205" y="110" width="61" height="94" rx="25" transform="rotate(14 236 157)"/></g>',
  '<rect x="124" y="7" width="72" height="226" rx="27" fill="url(#paint)"/><rect x="96" y="56" width="128" height="128" rx="36" fill="#1e2230" stroke="#a3aab4" stroke-width="6"/><circle cx="160" cy="120" r="43" fill="none" stroke="url(#paint)" stroke-width="7"/><path d="M139 98l21 22 31-16" fill="none" stroke="white" stroke-width="6" stroke-linecap="round"/>',
  '<rect x="83" y="19" width="154" height="201" rx="30" fill="url(#paint)"/><g fill="#232933" stroke="#616675" stroke-width="5"><circle cx="160" cy="69" r="23"/><circle cx="160" cy="151" r="48"/></g><circle cx="160" cy="151" r="24" fill="#485061"/><circle cx="160" cy="69" r="10" fill="#101420"/>'
];
function item(id:number, name:string, price:string, color:string, detail:string) {
  const kind = (id-1)%3;
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 240"><defs><linearGradient id="paint" x2="1" y2="1"><stop stop-color="white"/><stop offset=".47" stop-color="'+color+'"/><stop offset="1" stop-color="#343949"/></linearGradient></defs><ellipse cx="160" cy="220" rx="102" ry="8" fill="#14233a" opacity=".09"/><g transform="rotate(-10 160 120)">'+shapes[kind]+'</g></svg>';
  return {id,name,price,detail,category:['Headphones','Watches','Speakers'][kind],
    images:[{src:'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg),alt:name}]};
}
const products = [
  item(1,'Arc Studio','129','#a8a1ff','Over-ear headphones with soft cushions and a folding headband.'),
  item(2,'Tempo Mini','89','#66d8bb','A compact everyday watch with a soft silicone strap.'),
  item(3,'Room One','149','#efa57b','A two-way bookshelf speaker for a desk or reading nook.'),
  item(4,'Arc Air','99','#a2c5df','Lightweight wireless headphones in a cool blue finish.'),
  item(5,'Tempo Sport','119','#ff955a','A bright, easy-to-read watch for outdoor activities.'),
  item(6,'Room Mini','79','#c3a4ea','Portable audio in a small, rounded enclosure.')
];
const Products = createContext(products);
export const useProducts = () => useContext(Products);
export const money = (n:string|number) => '$'+Number(n).toFixed(2);
export function ProductsProvider({children}:React.PropsWithChildren) {
  const {cartItemCount} = useCart();
  return <Products.Provider value={products}><div className="woo">
    <header><Link className="brand" to="/">WooStore<span>.</span></Link>
    <nav><NavLink to="/shop">Shop</NavLink><NavLink to="/cart">Cart ({cartItemCount})</NavLink></nav></header>
    <main>{children}</main><footer>Preview store · Sample catalog · No real payments</footer>
  </div></Products.Provider>;
}
export function Collection({items}:{items:typeof products}) {
  const {addToCart,isInCart}=useCart();
  return <div className="grid">{items.map(p=><article key={p.id}>
    <Link to={'/product/'+p.id}><img alt={p.name} src={p.images[0].src}/><h3>{p.name}</h3></Link>
    <div className="row"><b>{money(p.price)}</b><button onClick={()=>addToCart(p)}>{isInCart(p.id)?'Add another':'Add to cart'}</button></div>
  </article>)}</div>;
}

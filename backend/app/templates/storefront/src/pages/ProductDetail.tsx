import React from 'react';
import {Link,useParams} from 'react-router-dom';
import {useProducts,money} from '../hooks/useProducts';
import {useCart} from '../hooks/useCart';
export default function ProductDetail() {
  const {id}=useParams();
  const p=useProducts().find(x=>x.id===Number(id));
  const {addToCart,isInCart}=useCart();
  if (!p) return <Link to="/shop">Product unavailable. Return to shop</Link>;
  return <section className="detail"><img src={p.images[0].src} alt={p.name}/><div>
    <Link to="/shop">← Shop</Link><h1>{p.name}</h1><p>{p.detail}</p><h2>{money(p.price)}</h2>
    <button onClick={()=>addToCart(p)}>{isInCart(p.id)?'Add another':'Add to cart'}</button>
    {isInCart(p.id)&&<Link className="view" to="/cart">View cart →</Link>}</div></section>;
}

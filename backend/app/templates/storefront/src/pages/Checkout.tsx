import React, {useState} from 'react';
import {Link} from 'react-router-dom';
import {useCart} from '../hooks/useCart';
import {money} from '../hooks/useProducts';
export default function Checkout() {
  const {cart,cartTotal,clearCart}=useCart();
  const [receipt,setReceipt]=useState('');
  if (receipt) return <><h1>Demo order confirmed</h1><p>{receipt} · No payment was taken.</p><Link to="/shop">Continue shopping →</Link></>;
  if (!cart.length) return <Link to="/shop">Add a product to check out →</Link>;
  return <><h1>Checkout</h1><p>Preview only. No payment or delivery will be processed.</p>
    {cart.map(r=><p key={r.cart_item_key}>{r.quantity} × {r.product.name} · {money(r.subtotal)}</p>)}
    <h2>Total {money(cartTotal)}</h2><button onClick={()=>{setReceipt(money(cartTotal));clearCart();}}>Place demo order</button>
    <Link className="view" to="/cart">Edit cart</Link></>;
}

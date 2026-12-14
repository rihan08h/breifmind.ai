import React from 'react';
import {Link} from 'react-router-dom';
import {money} from '../hooks/useProducts';
import {useCart} from '../hooks/useCart';
export default function Cart() {
  const {cart,cartTotal,updateQuantity,removeFromCart}=useCart();
  return <><h1>Your cart</h1>{cart.length===0?<Link to="/shop">Your cart is empty. Go shopping →</Link>:<>
    {cart.map(r=><section className="row line" key={r.cart_item_key}>
      <img src={r.product.images[0].src} alt=""/><b>{r.product.name}</b>
      <div className="row"><button aria-label={'Decrease '+r.product.name} onClick={()=>updateQuantity(r.cart_item_key,r.quantity-1)}>−</button>
      {r.quantity}<button aria-label={'Increase '+r.product.name} onClick={()=>updateQuantity(r.cart_item_key,r.quantity+1)}>+</button></div>
      <b>{money(r.subtotal)}</b><button className="remove" onClick={()=>removeFromCart(r.cart_item_key)}>Remove</button>
    </section>)}<div className="row"><h2>Total {money(cartTotal)}</h2><Link className="cta" to="/checkout">Checkout</Link></div>
  </>}</>;
}

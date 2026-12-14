import React from 'react';
import {Link} from 'react-router-dom';
import {Collection,useProducts} from '../hooks/useProducts';
export default function Home() {
  const products=useProducts();
  return <><section className="hero"><div><small>NEW ARRIVALS</small><h1>Everyday<br/>essentials.</h1>
    <Link className="cta" to="/shop">Explore the shop →</Link></div>
    <img src={products[0].images[0].src} alt="Arc Studio headphones"/></section>
    <h2>Featured picks</h2><Collection items={products.slice(0,3)}/></>;
}

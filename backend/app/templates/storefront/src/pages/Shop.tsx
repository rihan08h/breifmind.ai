import React, {useState} from 'react';
import {Collection,useProducts} from '../hooks/useProducts';
export default function Shop() {
  const products=useProducts();
  const [filter,setFilter]=useState('');
  const items=products.filter(p=> (p.name+' '+p.category).toLowerCase().includes(filter.trim().toLowerCase()));
  return <><h1>Shop</h1><input type="search" aria-label="Search products" placeholder="Search by name or category" value={filter}
    onChange={e=>setFilter(e.target.value)}/>{items.length?<Collection items={items}/>:<p>No matching products.</p>}</>;
}

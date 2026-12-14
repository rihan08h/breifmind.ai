import React, {createContext, useContext, useEffect, useState} from 'react';

export interface CartItem {
  cart_item_key: string;
  product: {
    id: number; name: string; price: string; regular_price?: string; sale_price?: string;
    images: {src: string; alt: string}[]; selectedColor?: string; selectedSize?: string;
  };
  quantity: number;
  selectedColor?: string;
  selectedSize?: string;
  subtotal: number;
}
export interface CartContextValue {
  cart: CartItem[];
  addToCart: (product: CartItem['product'], quantity?: number, options?: {color?: string; size?: string}) => void;
  removeFromCart: (key: string) => void;
  updateQuantity: (key: string, quantity: number) => void;
  clearCart: () => void;
  cartTotal: number;
  cartItemCount: number;
  isInCart: (id: number, color?: string, size?: string) => boolean;
}
const CartContext = createContext<CartContextValue | undefined>(undefined);
export function useCart() {
  const cart = useContext(CartContext);
  if (!cart) throw new Error('CartProvider is required');
  return cart;
}
function line(item: CartItem, quantity: number): CartItem {
  return {...item, quantity, subtotal: Math.round(Number(item.product.price) * 100) * quantity / 100};
}
const storageKey = 'woo-store.preview.cart.v1';
function loadCart(fallback: CartItem[]) {
  try {
    const rows = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (Array.isArray(rows) && rows.every(r => r?.product?.id && Number.isFinite(Number(r.product.price)) &&
      typeof r.product.name === 'string' && typeof r.product.images?.[0]?.src === 'string' &&
      typeof r.cart_item_key === 'string' && Number.isSafeInteger(r.quantity) && r.quantity > 0))
      return rows.map(r => line(r, r.quantity));
  } catch { /* Private storage may be unavailable. */ }
  return fallback;
}
export function CartProvider({children, initialCart = []}: React.PropsWithChildren<{initialCart?: CartItem[]}>) {
  const [cart, setCart] = useState<CartItem[]>(() => loadCart(initialCart));
  useEffect(() => {
    try { localStorage.setItem(storageKey, JSON.stringify(cart)); } catch { /* Session only. */ }
  }, [cart]);
  const value: CartContextValue = {
    cart,
    addToCart(product, quantity = 1, options = {}) {
      if (!Number.isSafeInteger(quantity) || quantity < 1) return;
      const key = JSON.stringify([product.id, options.color, options.size]);
      setCart(rows => rows.some(r => r.cart_item_key === key)
        ? rows.map(r => r.cart_item_key === key ? line(r, r.quantity + quantity) : r)
        : [...rows, line({cart_item_key: key, product, selectedColor: options.color,
            selectedSize: options.size, quantity, subtotal: 0}, quantity)]);
    },
    updateQuantity(key, quantity) {
      if (!Number.isSafeInteger(quantity)) return;
      setCart(rows => quantity <= 0 ? rows.filter(r => r.cart_item_key !== key)
        : rows.map(r => r.cart_item_key === key ? line(r, quantity) : r));
    },
    removeFromCart(key) { setCart(rows => rows.filter(r => r.cart_item_key !== key)); },
    clearCart() { setCart([]); },
    isInCart: (id, color, size) => cart.some(r => r.product.id === id &&
      r.selectedColor === color && r.selectedSize === size),
    cartTotal: cart.reduce((sum, r) => sum + Math.round(r.subtotal * 100), 0) / 100,
    cartItemCount: cart.reduce((sum, r) => sum + r.quantity, 0)
  };
  // This provider is imported from a .ts file and must remain valid plain TypeScript.
  return React.createElement(CartContext.Provider, {value}, children);
}

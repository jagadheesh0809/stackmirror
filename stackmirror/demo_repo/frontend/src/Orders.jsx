import axios from "axios";

export async function createOrder(order) {
  // Intentional demo bug: backend has no POST /api/orders endpoint.
  return axios.post("/api/orders", order);
}

export async function getProducts() {
  // Intentional demo bug: backend exposes /api/menu instead.
  return axios.get("/api/products");
}

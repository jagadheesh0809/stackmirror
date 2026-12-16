import { apiClient } from "./client";

export function getUser(userId: string) {
  return apiClient.get(`/users/${userId}`);
}

export function createUser(payload: object) {
  return apiClient.post("/users", payload);
}

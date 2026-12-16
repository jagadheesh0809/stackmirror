import axios from "axios";

export const API_BASE = "/api/v1";
export const apiClient = axios.create({ baseURL: API_BASE });

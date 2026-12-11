import axios from "axios";
import api from "./api";

export const TERMINAL_TOKEN_KEY = "hall_terminal_access_token";

const terminalApi = axios.create({
  baseURL: api.defaults.baseURL,
  headers: {
    "Content-Type": "application/json",
  },
});

terminalApi.interceptors.request.use((config) => {
  const token = sessionStorage.getItem(TERMINAL_TOKEN_KEY);
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

terminalApi.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      sessionStorage.removeItem(TERMINAL_TOKEN_KEY);
      window.dispatchEvent(new Event("terminal:unauthorized"));
    }
    return Promise.reject(error);
  },
);

export default terminalApi;

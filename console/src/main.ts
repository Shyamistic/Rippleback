import "./styles.css";
import "./styles-v1.css";
import { ConsoleApi } from "./api";
import { mountConsole } from "./app";
const app = document.getElementById("app");
if (app !== null) {
  void mountConsole(app, new ConsoleApi("/api", "/stream"));
}

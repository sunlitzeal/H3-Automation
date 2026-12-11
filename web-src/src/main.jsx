import { createRoot } from "react-dom/client";
import App from "./App";
/* CSS 与原版 <link> 加载顺序一致 */
import "./styles/style.css";
import "./styles/fix-layout.css";
import "./styles/storyboard.css";
import "./styles/access.css";

createRoot(document.getElementById("root")).render(<App />);

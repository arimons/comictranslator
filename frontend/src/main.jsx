import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App.jsx";
import { TOUCH_UI } from "./touch.js";

// 터치 화면(아이패드) 전용 크기·배치는 styles.css의 html.touch-ui 규칙이 맡는다
if (TOUCH_UI) document.documentElement.classList.add("touch-ui");

ReactDOM.createRoot(document.getElementById("root")).render(<App />);

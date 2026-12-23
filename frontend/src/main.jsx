import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MotionConfig } from "motion/react";
import { Toaster } from "sonner";
import { Tooltip } from "@base-ui/react/tooltip";
import { ConfirmProvider } from "./components/Confirm.jsx";
import App from "./App.jsx";
import "./styles.css";
import "./room/room.css";

function Root() {
  return (
    <MotionConfig reducedMotion="user">
      <Tooltip.Provider delay={350} closeDelay={80}>
        <ConfirmProvider>
          <App />
        </ConfirmProvider>
      </Tooltip.Provider>
      <Toaster theme="dark" position="bottom-right" closeButton
        mobileOffset={{ bottom: "calc(78px + env(safe-area-inset-bottom))", left: 12, right: 12 }} />
    </MotionConfig>
  );
}

createRoot(document.getElementById("root")).render(<StrictMode><Root /></StrictMode>);

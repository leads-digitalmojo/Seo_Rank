import { Suspense } from "react";
import { AppHome } from "./app-home";

export default function AppPage() {
  return (
    <Suspense>
      <AppHome />
    </Suspense>
  );
}

import { BrowserRouter as Router, Routes, Route, Link, useNavigate } from "react-router-dom"
import { Box, Text, Button, Spinner, useToast } from "@shared/ui"
import { useAuth } from "@shared/hooks useAuth"
import "./tailwind.css"

// CSS import for Tailwind
import "../tailwind.css"

export function App() {
  const navigate = useNavigate()
  const { isAuthenticated, login, logout } = useAuth()

  return (
    <Router>
      <Box p={4} textAlign="center">
        <h1>📧 Gmail Agent Dashboard</h1>

        {isAuthenticated ? (
          <>
            <nav className="mt-4">
              <Link to="/overview" className="Button primary mr-2">Overview</Link>
              <Link to="/emails" className="Button">Emails</Link>
              <Link to="/deadlines" className="Button">Deadlines</Link>
              <Link to="/companies" className="Button">Companies</Link>
              <Link to="/settings" className="Button">Settings</Link>
              <Button onClick={logout} variant="destructive" className="ml-2">
                Logout
              </Button>
            </nav>

            <section className="mt-6">
              <h2>Welcome to Gmail Agent</h2>
              <p>Your AI-powered placement mail intelligence and WhatsApp notification system</p>
            </section>
          </>
        ) : (
          <>
            <h3>Please authenticate to access the dashboard</h3>
            <Button onClick={() => navigate("/auth")}>Auth with Gmail</Button>
          </>
        )}
      </Box>
    </Router>
  )
}
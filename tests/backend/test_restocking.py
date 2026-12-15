"""
Tests for restocking API endpoints.
"""
from datetime import datetime, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def clear_restocking_orders():
    """Submitted orders are stored in memory, so reset them to keep tests independent."""
    main.restocking_orders.clear()
    yield
    main.restocking_orders.clear()


class TestRestockingRecommendations:
    """Test suite for the restocking recommendation endpoint."""

    def test_recommendations_structure(self, client):
        """Test the recommendation response has all expected fields."""
        response = client.get("/api/restocking/recommendations?budget=10000")
        assert response.status_code == 200

        data = response.json()
        for field in ["budget", "items", "total_cost", "remaining_budget",
                      "lead_time_days", "full_restock_cost"]:
            assert field in data

        for item in data["items"]:
            for field in ["sku", "name", "quantity", "unit_cost", "line_total", "lead_time_days"]:
                assert field in item
            assert item["quantity"] > 0

    def test_zero_budget_returns_no_items(self, client):
        """Test that a zero budget recommends nothing."""
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["items"] == []
        assert data["total_cost"] == 0
        assert data["lead_time_days"] == 0

    def test_default_budget_is_zero(self, client):
        """Test that omitting the budget behaves like a zero budget."""
        data = client.get("/api/restocking/recommendations").json()
        assert data["items"] == []

    def test_negative_budget_rejected(self, client):
        """Test that a negative budget returns 400."""
        response = client.get("/api/restocking/recommendations?budget=-5")
        assert response.status_code == 400
        assert "detail" in response.json()

    @pytest.mark.parametrize("budget", [100, 1500, 5000, 9000, 50000])
    def test_total_never_exceeds_budget(self, client, budget):
        """Test that recommended spend stays within the budget."""
        data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
        assert data["total_cost"] <= budget
        assert abs(data["total_cost"] + data["remaining_budget"] - budget) < 0.01

    def test_only_increasing_trend_items(self, client):
        """Test that only items with growing demand are recommended."""
        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}
        data = client.get("/api/restocking/recommendations?budget=50000").json()
        assert len(data["items"]) > 0
        for item in data["items"]:
            assert forecasts[item["sku"]]["trend"] == "increasing"

    def test_quantity_capped_at_growth_gap(self, client):
        """Test that no item is recommended beyond its forecast growth."""
        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        for item in data["items"]:
            f = forecasts[item["sku"]]
            assert item["quantity"] == f["forecasted_demand"] - f["current_demand"]

    def test_full_budget_matches_full_restock_cost(self, client):
        """Test that spending the full restock cost buys every growth gap."""
        full_cost = client.get("/api/restocking/recommendations?budget=0").json()["full_restock_cost"]
        data = client.get(f"/api/restocking/recommendations?budget={full_cost}").json()
        assert abs(data["total_cost"] - full_cost) < 0.01

    def test_larger_gap_ranked_first(self, client):
        """Test that the item with the biggest growth gap comes first."""
        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        gaps = [
            forecasts[i["sku"]]["forecasted_demand"] - forecasts[i["sku"]]["current_demand"]
            for i in data["items"]
        ]
        assert gaps == sorted(gaps, reverse=True)

    def test_lead_time_is_longest_item(self, client):
        """Test that the order lead time is the maximum across items."""
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        assert data["lead_time_days"] == max(i["lead_time_days"] for i in data["items"])

    def test_line_totals_calculation(self, client):
        """Test that line totals equal quantity times unit cost."""
        data = client.get("/api/restocking/recommendations?budget=5000").json()
        for item in data["items"]:
            assert abs(item["line_total"] - item["quantity"] * item["unit_cost"]) < 0.01


class TestRestockingOrders:
    """Test suite for submitting and listing restocking orders."""

    def _place(self, client, items, budget=100000):
        return client.post("/api/restocking-orders", json={"items": items, "budget": budget})

    def test_list_empty_initially(self, client):
        """Test that no orders exist before any are placed."""
        response = client.get("/api/restocking-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_place_order_success(self, client):
        """Test that a valid order is created with status 201."""
        response = self._place(client, [{"sku": "WDG-001", "quantity": 10}])
        assert response.status_code == 201

        order = response.json()
        assert order["order_number"].startswith("RST-")
        assert order["status"] == "Submitted"
        assert order["items"][0]["sku"] == "WDG-001"
        assert order["items"][0]["quantity"] == 10
        assert abs(order["total_cost"] - 10 * order["items"][0]["unit_cost"]) < 0.01

    def test_expected_delivery_uses_longest_lead_time(self, client):
        """Test that delivery date is order date plus the slowest item's lead time."""
        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}
        skus = ["WDG-001", "FLT-405"]
        order = self._place(client, [{"sku": s, "quantity": 1} for s in skus]).json()

        expected_days = max(forecasts[s]["lead_time_days"] for s in skus)
        assert order["lead_time_days"] == expected_days

        placed = datetime.fromisoformat(order["order_date"])
        delivery = datetime.fromisoformat(order["expected_delivery"])
        assert delivery - placed == timedelta(days=expected_days)

    def test_prices_come_from_server_not_client(self, client):
        """Test that client-supplied prices are ignored."""
        response = self._place(client, [{"sku": "WDG-001", "quantity": 2, "unit_cost": 0.01}])
        assert response.status_code == 201
        assert response.json()["items"][0]["unit_cost"] > 0.01

    def test_over_budget_rejected(self, client):
        """Test that an order above the budget returns 400."""
        response = self._place(client, [{"sku": "WDG-001", "quantity": 100}], budget=10)
        assert response.status_code == 400
        assert "budget" in response.json()["detail"].lower()
        assert client.get("/api/restocking-orders").json() == []

    def test_empty_items_rejected(self, client):
        """Test that an order with no items returns 400."""
        response = self._place(client, [])
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_unknown_sku_rejected(self, client):
        """Test that an unknown SKU returns 400."""
        response = self._place(client, [{"sku": "NOPE-000", "quantity": 1}])
        assert response.status_code == 400

    @pytest.mark.parametrize("quantity", [0, -3])
    def test_non_positive_quantity_rejected(self, client, quantity):
        """Test that zero or negative quantities return 400."""
        response = self._place(client, [{"sku": "WDG-001", "quantity": quantity}])
        assert response.status_code == 400

    def test_missing_fields_return_validation_error(self, client):
        """Test that a malformed body returns 422."""
        response = client.post("/api/restocking-orders", json={"items": []})
        assert response.status_code == 422

    def test_placed_order_appears_in_list_newest_first(self, client):
        """Test that submitted orders are listed with the newest first."""
        first = self._place(client, [{"sku": "WDG-001", "quantity": 1}]).json()
        second = self._place(client, [{"sku": "GSK-203", "quantity": 1}]).json()

        listed = client.get("/api/restocking-orders").json()
        assert [o["id"] for o in listed] == [second["id"], first["id"]]
        assert first["order_number"] != second["order_number"]

    def test_recommendation_can_be_placed_as_order(self, client):
        """Test the end-to-end flow: recommend, then place the recommended order."""
        rec = client.get("/api/restocking/recommendations?budget=9000").json()
        items = [{"sku": i["sku"], "quantity": i["quantity"]} for i in rec["items"]]
        response = self._place(client, items, budget=9000)

        assert response.status_code == 201
        assert abs(response.json()["total_cost"] - rec["total_cost"]) < 0.01
        assert response.json()["lead_time_days"] == rec["lead_time_days"]

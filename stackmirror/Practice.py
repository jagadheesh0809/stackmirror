import pandas as pd

df = pd.read_csv(
    "data/student_performance_synthetic.csv"
)

print(df.head())
print("Dataset shape:", df.shape)
print(df.isnull().sum())
print("Duplicates:", df.duplicated().sum())